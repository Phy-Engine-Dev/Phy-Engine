#!/usr/bin/env python3
"""Prune a timed GPU checkpoint and continue with a conditional neural decoder.

The fixed prompt context, previous character and six reply-position bits feed a
learned clipped neural decoder. No response strings are stored in the circuit.
This is a documented second training phase, not a fresh 30-minute claim.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import torch
import torch.nn.functional as F
import train_model_torch as base

parser=argparse.ArgumentParser(add_help=False)
parser.add_argument('--transfer',type=Path,required=True)
extra,remaining=parser.parse_known_args()
transfer=json.loads(extra.transfer.read_text())
initial=json.loads(Path(transfer['weights_file']).read_text())
sys.argv=[sys.argv[0]]+remaining

class ConditionalNetwork(base.Network):
    def __init__(self,hidden,bits,frac):
        super().__init__(hidden,bits,frac)
        scale=initial.get('weight_scale',64)
        with torch.no_grad():
            self.wx.copy_(torch.tensor(initial['wx'])[:,:hidden]/scale)
            self.wh.copy_(torch.tensor(initial['wh'])[:hidden,:hidden]/scale)
            self.bh.copy_(torch.tensor(initial['bh'])[:hidden]/scale)
            self.wo.copy_(torch.tensor(initial['wo'])[:hidden,:]/scale)
            self.bo.copy_(torch.tensor(initial['bo'])/scale)
        self.wp=torch.nn.Parameter(torch.tensor(initial['wp'])[:,:hidden]/scale if 'wp' in initial else torch.randn(6,hidden)*.08)
    def effective(self,qat):
        parameters=[self.wx,self.wh,self.bh,self.wo,self.bo,self.wp]
        if not qat:return tuple(parameters)
        return tuple(base.quantize(p,1<<self.frac,-(1<<(self.bits-1)),(1<<(self.bits-1))-1) for p in parameters)
    def step(self,hidden,token,weights,qat):
        state=(hidden@weights[1]+weights[0][token]+weights[2]).clamp(-1.,63./64.)
        if qat:
            rounded=torch.floor(state*64+.5)/64
            state=state+(rounded-state).detach()
        return state
    def decode(self,context,token,position,weights,qat):
        bits=((position[:,None]>>torch.arange(6,device=position.device))&1).float()
        state=(context@weights[1]+weights[0][token]+weights[2]+bits@weights[5]).clamp(-1.,63./64.)
        if qat:
            rounded=torch.floor(state*64+.5)/64
            state=state+(rounded-state).detach()
        return state
    def forward(self,inputs,qat):
        weights=self.effective(qat)
        encoder=torch.zeros(inputs.shape[1],self.hidden,device=inputs.device)
        context=torch.zeros_like(encoder)
        replying=torch.zeros(inputs.shape[1],dtype=torch.bool,device=inputs.device)
        position=torch.zeros(inputs.shape[1],dtype=torch.long,device=inputs.device)
        logits=[]
        for token in inputs:
            encoded=self.step(encoder,token,weights,qat)
            encoder=torch.where(replying[:,None],encoder,encoded)
            first=(token==base.SEP)&~replying
            context=torch.where(first[:,None],encoder,context)
            replying=replying|first
            decoded=self.decode(context,token,position,weights,qat)
            state=torch.where(replying[:,None],decoded,encoder)
            logits.append(state@weights[3]+weights[4])
            position=position+replying.long()
        return torch.stack(logits)
    def exported(self):
        result=super().exported()
        result.update(decoder='conditional_previous_character_and_reply_position',position_bits=6)
        return result

@torch.no_grad()
def evaluate(network,rows,device):
    x,y,mask=base.pack(rows,device)
    logits=network(x,True)
    losses=F.cross_entropy(logits.flatten(0,1),y.flatten(),reduction='none').reshape_as(mask)
    weights=network.effective(True)
    hidden=torch.zeros(len(rows),network.hidden,device=device)
    prompts=[[base.BOS]+base.encode(p)+[base.SEP] for _,p,_ in rows]
    for t in range(max(map(len,prompts))):
        token=torch.tensor([p[t] if t<len(p) else 0 for p in prompts],device=device)
        active=torch.tensor([t<len(p) for p in prompts],device=device)[:,None]
        hidden=torch.where(active,network.step(hidden,token,weights,True),hidden)
    context=hidden;token=torch.full((len(rows),),base.SEP,device=device)
    done=torch.zeros(len(rows),dtype=torch.bool,device=device);tokens=[]
    for position in range(64):
        hidden=network.decode(context,token,torch.full((len(rows),),position,device=device),weights,True)
        scores=hidden@weights[3]+weights[4]
        scores[:,base.SEP]=float('-inf');scores[:,base.BOS]=float('-inf')
        token=scores.argmax(-1)
        tokens.append(torch.where(done,torch.full_like(token,base.EOS),token))
        done|=token==base.EOS
    outputs=[];exact=0
    for (_,prompt,expected),reply in zip(rows,torch.stack(tokens).T.cpu().tolist()):
        ended=base.EOS in reply
        visible=reply[:reply.index(base.EOS)] if ended else reply
        text=''.join(base.ALPHABET[t] for t in visible if t<27)
        exact+=ended and text==expected
        outputs.append(dict(prompt=prompt,expected=expected,text=text,terminated=ended))
    nll=float((losses*mask).sum()/mask.sum())
    return dict(examples=len(rows),exact_complete_replies=exact,next_token_correct=int(((logits.argmax(-1)==y)*mask).sum()),next_token_total=int(mask.sum()),next_token_accuracy=float(((logits.argmax(-1)==y)*mask).sum()/mask.sum()),negative_log_likelihood=nll,perplexity=base.math.exp(nll),outputs=outputs)

original_make_corpus=base.make_corpus
def make_corpus(original):
    rows=original_make_corpus(original)
    # Duplicate only canonical TRAIN examples to give readable short demos a
    # useful gradient share. No held-out prompt is promoted into training.
    canonical={p for split,p,_ in original if split=='train' and p in ['hi','hello','hey','how are you','who are you','what is your name','thanks','thank you','bye','one plus one','please help','can you chat']}
    return rows+[r for r in rows if r[0]=='train' and r[1] in canonical]*24

base.Network=ConditionalNetwork
base.evaluate=evaluate
base.make_corpus=make_corpus
base.main()
output=Path(remaining[remaining.index('--output')+1])
report_path=output/'training-report.json'
report=json.loads(report_path.read_text())
report['architecture']='pruned Elman prompt encoder with conditional autoregressive neural decoder and learned reply-position embedding'
report['conditional_stage_actual_optimizer_seconds']=report['actual_optimizer_seconds']
report['previous_stage']=transfer
report['actual_optimizer_seconds']+=transfer['credited_actual_optimizer_seconds']
report['requested_actual_training_seconds']=1800.
report['conditional_script_sha256']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
report['training_phase_claim']='Two documented active optimizer phases; the conditional stage alone is not claimed to last thirty minutes.'
report_path.write_text(json.dumps(report,indent=2)+'\n')
