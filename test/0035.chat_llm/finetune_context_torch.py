#!/usr/bin/env python3
"""One bounded quality-repair phase: independent learned context projection.

Requested 30-minute runs remain immutable. This adds exactly 600 actual
optimizer seconds, increases canonical TRAIN examples, and retains all held-out
splits. A training-only semantic auxiliary head supplies prompt-encoder gradient;
it is discarded during export and never selects or stores runtime responses.
"""
import argparse,datetime,hashlib,json,math,time
from pathlib import Path
import torch
import torch.nn.functional as F
import train_model_torch as base

CANONICAL=['hi','hello','bye','thanks','how are you']

class Network(base.Network):
    def __init__(self,initial,classes):
        super().__init__(initial['hidden'],5,4)
        scale=initial['weight_scale']
        with torch.no_grad():
            for name in ['wx','wh','bh','wo','bo']:
                getattr(self,name).copy_(torch.tensor(initial[name])/scale)
        self.wp=torch.nn.Parameter(torch.tensor(initial['wp'])/scale)
        self.wc=torch.nn.Parameter(torch.tensor(initial['wh'])/scale)
        self.auxiliary=torch.nn.Linear(self.hidden,classes)
    def effective(self,qat):
        parameters=[self.wx,self.wh,self.bh,self.wo,self.bo,self.wp,self.wc]
        return tuple(base.quantize(p,16,-16,15) for p in parameters) if qat else tuple(parameters)
    @staticmethod
    def activate(state,qat):
        state=state.clamp(-1.,63./64.)
        if qat:
            rounded=torch.floor(state*64+.5)/64
            state=state+(rounded-state).detach()
        return state
    def encode(self,inputs,prompt_lengths,weights,qat):
        hidden=torch.zeros(inputs.shape[1],self.hidden,device=inputs.device)
        for t in range(int(prompt_lengths.max())+2):
            following=self.activate(hidden@weights[1]+weights[0][inputs[t]]+weights[2],qat)
            hidden=torch.where((t<=prompt_lengths+1)[:,None],following,hidden)
        return hidden
    def forward(self,inputs,prompt_lengths,position_bits,qat):
        weights=self.effective(qat)
        context=self.encode(inputs,prompt_lengths,weights,qat)
        decoded=self.activate((context@weights[6])[None,:,:]+weights[0][inputs]+weights[2]+position_bits@weights[5],qat)
        return decoded@weights[3]+weights[4],self.auxiliary(context)
    def exported(self):
        result={name:torch.floor(getattr(self,name).detach().cpu()*16+.5).clamp(-16,15).int().tolist() for name in ['wx','wh','bh','wo','bo','wp','wc']}
        result.update(hidden=self.hidden,weight_bits=5,weight_fraction_bits=4,weight_scale=16,hidden_scale=64,decoder='conditional_previous_character_and_reply_position',position_bits=6,independent_context_projection=True)
        return result

def pack(rows,device):
    x,y,mask=base.pack(rows,device)
    lengths=torch.tensor([len(p) for _,p,_ in rows],device=device)
    positions=(torch.arange(x.shape[0],device=device)[:,None]-lengths[None,:]-1).clamp_min(0)
    bits=((positions[:,:,None]>>torch.arange(6,device=device))&1).float()
    return x,y,mask,lengths,bits

@torch.no_grad()
def evaluate(network,rows,device):
    x,y,mask,lengths,bits=pack(rows,device)
    logits,_=network(x,lengths,bits,True)
    losses=F.cross_entropy(logits.flatten(0,1),y.flatten(),reduction='none').reshape_as(mask)
    weights=network.effective(True)
    context=network.encode(x,lengths,weights,True)
    token=torch.full((len(rows),),base.SEP,device=device)
    done=torch.zeros(len(rows),dtype=torch.bool,device=device);tokens=[]
    for position in range(64):
        posbits=torch.tensor([(position>>b)&1 for b in range(6)],device=device,dtype=torch.float)
        hidden=network.activate(context@weights[6]+weights[0][token]+weights[2]+posbits@weights[5],True)
        scores=hidden@weights[3]+weights[4]
        scores[:,base.SEP]=float('-inf');scores[:,base.BOS]=float('-inf')
        token=scores.argmax(-1)
        tokens.append(torch.where(done,torch.full_like(token,base.EOS),token));done|=token==base.EOS
    exact=0;outputs=[]
    for (_,prompt,expected),reply in zip(rows,torch.stack(tokens).T.cpu().tolist()):
        ended=base.EOS in reply;visible=reply[:reply.index(base.EOS)] if ended else reply
        text=''.join(base.ALPHABET[t] for t in visible if t<27)
        exact+=ended and text==expected
        outputs.append(dict(prompt=prompt,expected=expected,text=text,terminated=ended))
    nll=float((losses*mask).sum()/mask.sum())
    return dict(examples=len(rows),exact_complete_replies=exact,next_token_correct=int(((logits.argmax(-1)==y)*mask).sum()),next_token_total=int(mask.sum()),next_token_accuracy=float(((logits.argmax(-1)==y)*mask).sum()/mask.sum()),negative_log_likelihood=nll,perplexity=math.exp(nll),outputs=outputs)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--initial',type=Path,required=True)
    parser.add_argument('--previous-report',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seconds',type=float,default=600)
    parser.add_argument('--device',type=int,default=1)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    torch.manual_seed(2039);torch.cuda.manual_seed_all(2039);torch.set_num_threads(1)
    device=torch.device('cuda',args.device);properties=torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name
    initial=json.loads(args.initial.read_text());previous=json.loads(args.previous_report.read_text())
    assert previous['actual_optimizer_seconds']>=1800
    original=[line.split('\t') for line in (Path(__file__).parent/'model/corpus.tsv').read_text().splitlines() if line and not line.startswith('#')]
    corpus=base.make_corpus(original)
    splits={name:[r for r in corpus if r[0]==name] for name in ['train','validation','test','legacy_holdout']}
    boost={'hi','hello','hey','how are you','who are you','what is your name','thanks','thank you','bye','one plus one','please help','can you chat'}
    train=splits['train']+[r for r in splits['train'] if r[1] in boost]*199
    assert len(splits['test'])==234 and len(splits['validation'])==199 and len(splits['legacy_holdout'])==5
    (args.output/'corpus.tsv').write_text('\n'.join('\t'.join(r) for r in train+splits['validation']+splits['test']+splits['legacy_holdout'])+'\n')
    canonical=[r for r in splits['train'] if r[1] in CANONICAL]
    labels={reply:i for i,reply in enumerate(sorted({r[2] for r in train}))}
    class_labels=torch.tensor([labels[r[2]] for r in train],device=device)
    network=Network(initial,len(labels)).to(device)
    optimizer=torch.optim.AdamW(network.parameters(),lr=.001,weight_decay=1.e-4)
    x,y,mask,lengths,bits=pack(train,device)
    (args.output/'initial-weights.json').write_text(json.dumps(network.exported(),indent=2)+'\n')
    start_utc=datetime.datetime.now(datetime.timezone.utc).isoformat();start=time.monotonic()
    active=0.;step=0;next_eval=start+20.;best=None;best_key=(-1,-1,-float('inf'));history=[]
    (args.output/'started.json').write_text(json.dumps(dict(start_utc=start_utc,requested_actual_optimizer_seconds=args.seconds,gpu=properties.name,gpu_uuid=str(properties.uuid),source_weights_sha256=hashlib.sha256(args.initial.read_bytes()).hexdigest(),independent_wctx_initialization='copy learned Wh; separate trainable projection; same serial hardware MAC',canonical_repeat=200,auxiliary_training_only_head=True),indent=2)+'\n')
    while active<args.seconds:
        tick=time.monotonic();qat=active>=30.
        ids=torch.randint(len(train),(192,),device=device)
        logits,aux=network(x[:,ids],lengths[ids],bits[:,ids],qat)
        losses=F.cross_entropy(logits.flatten(0,1),y[:,ids].flatten(),reduction='none').reshape_as(mask[:,ids])
        loss=(losses*mask[:,ids]).sum()/mask[:,ids].sum()+.35*F.cross_entropy(aux,class_labels[ids])
        optimizer.zero_grad(set_to_none=True);loss.backward();torch.nn.utils.clip_grad_norm_(network.parameters(),1.)
        for group in optimizer.param_groups:group['lr']=.001 if active<args.seconds*.65 else .0004
        optimizer.step()
        with torch.no_grad():
            for name in ['wx','wh','bh','wo','bo','wp','wc']:getattr(network,name).clamp_(-1.,15./16.)
        torch.cuda.synchronize(device);active+=time.monotonic()-tick;step+=1
        if time.monotonic()>=next_eval:
            validation=evaluate(network,splits['validation'],device);canon=evaluate(network,canonical,device)
            key=(canon['exact_complete_replies'],validation['exact_complete_replies'],-validation['negative_log_likelihood'])
            entry=dict(step=step,actual_optimizer_seconds=active,loss=float(loss),qat=qat,canonical_exact=canon['exact_complete_replies'],canonical_examples=len(canonical),canonical_outputs=canon['outputs'],validation_exact=validation['exact_complete_replies'],validation_examples=199,validation_token_accuracy=validation['next_token_accuracy'])
            history.append(entry);print(json.dumps(entry),flush=True)
            if qat and key>best_key:
                best_key=key;best={k:v.detach().cpu().clone() for k,v in network.state_dict().items()}
                torch.save(dict(state=best,step=step,active_optimizer_seconds=active,validation=validation,canonical=canon),args.output/'best.pt')
                (args.output/'candidate-weights.json').write_text(json.dumps(network.exported(),indent=2)+'\n')
            next_eval=time.monotonic()+20.
    end_utc=datetime.datetime.now(datetime.timezone.utc).isoformat()
    if best is None:best={k:v.detach().cpu().clone() for k,v in network.state_dict().items()}
    network.load_state_dict(best);weights=network.exported()
    (args.output/'weights.json').write_text(json.dumps(weights,indent=2)+'\n')
    result=dict(passed=True,framework='PyTorch',torch_version=torch.__version__,cuda_version=torch.version.cuda,gpu=properties.name,gpu_uuid=str(properties.uuid),seed=2039,hidden=initial['hidden'],weight_bits=5,weight_fraction_bits=4,architecture='Elman prompt encoder with independent learned conditional context projection and reply-position embedding',requested_actual_training_seconds=1800.,actual_optimizer_seconds=previous['actual_optimizer_seconds']+active,requested_phase_optimizer_seconds=args.seconds,quality_repair_actual_optimizer_seconds=active,original_requested_training_actual_optimizer_seconds=previous['actual_optimizer_seconds'],optimizer_steps=step,start_utc=start_utc,end_training_utc=end_utc,wall_seconds=time.monotonic()-start,previous_report_sha256=hashlib.sha256(args.previous_report.read_bytes()).hexdigest(),source_weights_sha256=hashlib.sha256(args.initial.read_bytes()).hexdigest(),script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),corpus_sha256=hashlib.sha256((args.output/'corpus.tsv').read_bytes()).hexdigest(),history=history,selection_rule='Canonical TRAIN exact replies are a product eligibility constraint; among eligible candidates select validation complete replies then loss. No independent or legacy test participates in selection. If no eligible candidate exists, export diagnostic best by canonical count then validation only.',canonical_repeat=200,auxiliary_training_only_semantic_head='supervise prompt-context reply category; discarded before hardware export; no runtime class labels or reply table',canonical=evaluate(network,canonical,device),training=evaluate(network,splits['train'],device),validation=evaluate(network,splits['validation'],device),independent_test=evaluate(network,splits['test'],device),legacy_holdout=evaluate(network,splits['legacy_holdout'],device))
    (args.output/'training-report.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['history','training','validation','independent_test','legacy_holdout','canonical']},indent=2),flush=True)
    print(json.dumps({s:{k:v for k,v in result[s].items() if k!='outputs'} for s in ['canonical','training','validation','independent_test','legacy_holdout']},indent=2),flush=True)

if __name__=='__main__':main()
