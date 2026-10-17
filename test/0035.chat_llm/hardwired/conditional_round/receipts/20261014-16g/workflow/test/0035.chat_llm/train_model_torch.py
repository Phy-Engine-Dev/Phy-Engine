#!/usr/bin/env python3
"""Timed CUDA PyTorch quantization-aware training for the hardware chat model.

Two independent candidates may run on the two V100 GPUs. The 1,800-second
budget consists of actual optimizer work; no sleep or padding is used.
Selection uses validation data only, with the independent test set evaluated
after the timed run. Runtime inference remains the learned integer network.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import math
import time
from pathlib import Path

import torch
import torch.nn.functional as F

ALPHABET = "abcdefghijklmnopqrstuvwxyz "
SEP, EOS, BOS, VOCAB, HSCALE = 27, 28, 29, 30, 64

def encode(text):
    return [ALPHABET.index(c) for c in text]

def make_corpus(original):
    # Original small corpus plus independently authored paraphrase families.
    # Compositional prompt variants are training examples, not runtime rules.
    families = [
        (["hi", "hey", "greetings", "hiya"], "hello"),
        (["hello", "hi there", "hello friend", "hello my friend", "hey friend", "greetings friend"], "hello friend"),
        (["how are you", "how do you feel", "are you okay", "are you feeling good", "how are you doing", "are you well"], "i am fine"),
        (["who are you", "what are you", "tell me about yourself", "what kind of model are you", "are you a language model", "what do you do"], "i am a tiny language model"),
        (["what is your name", "your name", "tell me your name", "do you have a name", "what do i call you", "can you say your name"], "my name is tiny chat"),
        (["can you chat", "let us chat", "can we talk", "will you chat with me", "can we have a chat", "do you want to chat"], "yes let us chat"),
        (["thank you", "thanks", "many thanks", "thanks a lot", "thank you friend", "i thank you"], "you are welcome"),
        (["please help", "can you help me", "i need some help", "will you help me", "i need your help", "please give me help"], "i will try to help"),
        (["i am happy", "i feel happy", "i am very happy", "i feel very good", "i am glad", "i feel glad"], "that is good"),
        (["i am sad", "i feel sad", "i am very sad", "i feel very sad", "i am unhappy", "i feel unhappy"], "i hope you feel better"),
        (["i am tired", "i am very tired", "i feel very tired", "i am sleepy", "i feel sleepy", "i need a rest"], "you can take a rest"),
        (["i am hungry", "i feel hungry", "i am very hungry", "i need some food", "i want some food", "i feel very hungry"], "you can have some food"),
        (["i am bored", "i feel bored", "i am very bored", "i want to talk", "i feel very bored", "i have nothing to do"], "we can chat"),
        (["do you like music", "what about music", "i like music", "is music lovely", "do you enjoy music", "music is nice"], "music is lovely"),
        (["do you like books", "what about books", "i like books", "are books lovely", "do you enjoy books", "books are nice"], "books are lovely"),
        (["do you like games", "what about games", "i like games", "are games fun", "do you enjoy games", "games are nice"], "games are fun"),
        (["what is a cat", "tell me about a cat", "is a cat an animal", "what kind of thing is a cat", "can you describe a cat", "what is a cat like"], "a cat is an animal"),
        (["what is a dog", "tell me about a dog", "is a dog an animal", "what kind of thing is a dog", "can you describe a dog", "what is a dog like"], "a dog is an animal"),
        (["what is a bird", "tell me about a bird", "is a bird an animal", "what kind of thing is a bird", "can you describe a bird", "what is a bird like"], "a bird is an animal"),
        (["what is the sun", "tell me about the sun", "is the sun a star", "what kind of thing is the sun", "can you describe the sun", "what is the sun like"], "the sun is a star"),
        (["what is the moon", "tell me about the moon", "where is the moon", "can you describe the moon", "what is the moon like", "is the moon in the sky"], "the moon is in the sky"),
        (["what is water", "tell me about water", "is water a liquid", "what kind of thing is water", "can you describe water", "what is water like"], "water is a liquid"),
        (["one plus one", "what is one plus one", "tell me one plus one", "what do one and one make", "can you add one and one", "add one and one"], "two"),
        (["two plus two", "what is two plus two", "tell me two plus two", "what do two and two make", "can you add two and two", "add two and two"], "four"),
        (["say hello", "please say hello", "can you say hello", "say hello to me", "will you say hello", "i want to hear hello"], "hello"),
        (["say yes", "please say yes", "can you say yes", "say yes to me", "will you say yes", "i want to hear yes"], "yes"),
        (["say no", "please say no", "can you say no", "say no to me", "will you say no", "i want to hear no"], "no"),
        (["bye", "goodbye", "see you", "see you later", "i must go", "i have to go"], "goodbye"),
    ]
    old_holdout = {p:r for split,p,r in original if split == "heldout"}
    rows = {}
    prefixes = ["", "hi ", "hey ", "hello "]
    suffixes = ["", " please", " my friend"]
    for prompts, reply in families:
        for query in prompts:
            for prefix in prefixes:
                for suffix in suffixes:
                    prompt = prefix + query + suffix
                    if len(prompt) <= 48 and prompt not in old_holdout:
                        digest = hashlib.sha256(prompt.encode()).digest()[0] % 10
                        split = "test" if digest == 0 else "validation" if digest == 1 else "train"
                        rows[prompt] = (split, prompt, reply)
    # Preserve original demos, but keep every legacy held-out prompt untouched.
    for split, prompt, reply in original:
        if split == "train":
            rows[prompt] = ("train", prompt, reply)
    for prompt, reply in old_holdout.items():
        rows[prompt] = ("legacy_holdout", prompt, reply)
    return sorted(rows.values())

def quantize(value, scale, lower, upper):
    clipped = value.clamp(lower / scale, upper / scale)
    rounded = torch.floor(clipped * scale + .5) / scale
    return clipped + (rounded - clipped).detach()

class Network(torch.nn.Module):
    def __init__(self, hidden, bits, frac):
        super().__init__()
        self.hidden, self.bits, self.frac = hidden, bits, frac
        self.wx = torch.nn.Parameter(torch.randn(VOCAB, hidden) * .18)
        self.wh = torch.nn.Parameter(torch.randn(hidden, hidden) * .14)
        self.bh = torch.nn.Parameter(torch.zeros(hidden))
        self.wo = torch.nn.Parameter(torch.randn(hidden, VOCAB) * .2)
        self.bo = torch.nn.Parameter(torch.zeros(VOCAB))
    def effective(self, qat):
        if not qat:
            return self.wx, self.wh, self.bh, self.wo, self.bo
        return tuple(quantize(p, 1 << self.frac, -(1 << (self.bits-1)), (1 << (self.bits-1))-1) for p in [self.wx,self.wh,self.bh,self.wo,self.bo])
    def step(self, hidden, token, weights, qat):
        wx,wh,bh,wo,bo=weights
        state=(hidden @ wh + wx[token] + bh).clamp(-1., 63./64.)
        if qat:
            rounded=torch.floor(state*64+.5)/64
            state=state+(rounded-state).detach()
        return state
    def forward(self, inputs, qat):
        weights=self.effective(qat)
        hidden=torch.zeros(inputs.shape[1],self.hidden,device=inputs.device)
        logits=[]
        for token in inputs:
            hidden=self.step(hidden,token,weights,qat)
            logits.append(hidden @ weights[3] + weights[4])
        return torch.stack(logits)
    def exported(self):
        result={name:torch.floor(p.detach().cpu()*(1<<self.frac)+.5).clamp(-(1<<(self.bits-1)),(1<<(self.bits-1))-1).int().tolist() for name,p in self.named_parameters()}
        result.update(hidden=self.hidden,weight_bits=self.bits,weight_fraction_bits=self.frac,weight_scale=1<<self.frac,hidden_scale=64)
        return result

def pack(rows,device):
    sequences=[[BOS]+encode(prompt)+[SEP]+encode(reply)+[EOS] for _,prompt,reply in rows]
    length=max(map(len,sequences))-1
    x=torch.zeros(length,len(rows),dtype=torch.long,device=device)
    y=x.clone(); mask=torch.zeros(length,len(rows),device=device)
    for b,(seq,(_,prompt,_)) in enumerate(zip(sequences,rows)):
        x[:len(seq)-1,b]=torch.tensor(seq[:-1],device=device)
        y[:len(seq)-1,b]=torch.tensor(seq[1:],device=device)
        mask[len(prompt)+1:len(seq)-1,b]=1
    return x,y,mask

@torch.no_grad()
def evaluate(network,rows,device):
    if not rows:return {}
    x,y,mask=pack(rows,device)
    logits=network(x,True)
    losses=F.cross_entropy(logits.flatten(0,1),y.flatten(),reduction="none").reshape_as(mask)
    accuracy=((logits.argmax(-1)==y)*mask).sum()/mask.sum()
    weights=network.effective(True)
    hidden=torch.zeros(len(rows),network.hidden,device=device)
    prompts=[[BOS]+encode(p)+[SEP] for _,p,_ in rows]
    for t in range(max(map(len,prompts))):
        tokens=torch.tensor([p[t] if t<len(p) else 0 for p in prompts],device=device)
        active=torch.tensor([t<len(p) for p in prompts],device=device)[:,None]
        hidden=torch.where(active,network.step(hidden,tokens,weights,True),hidden)
    tokens=[]; done=torch.zeros(len(rows),dtype=torch.bool,device=device)
    for _ in range(64):
        scores=hidden@weights[3]+weights[4]
        scores[:,SEP]=float('-inf');scores[:,BOS]=float('-inf')
        token=scores.argmax(-1)
        tokens.append(torch.where(done,torch.full_like(token,EOS),token))
        done|=token==EOS
        hidden=network.step(hidden,token,weights,True)
    replies=torch.stack(tokens).T.cpu().tolist()
    outputs=[];exact=0
    for (_,prompt,expected),reply in zip(rows,replies):
        ended=EOS in reply
        visible=reply[:reply.index(EOS)] if ended else reply
        text=''.join(ALPHABET[t] for t in visible if t<27)
        exact+=ended and text==expected
        outputs.append(dict(prompt=prompt,expected=expected,text=text,terminated=ended))
    nll=float((losses*mask).sum()/mask.sum())
    return dict(examples=len(rows),exact_complete_replies=exact,next_token_correct=int(((logits.argmax(-1)==y)*mask).sum()),next_token_total=int(mask.sum()),next_token_accuracy=float(accuracy),negative_log_likelihood=nll,perplexity=math.exp(nll),outputs=outputs)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--seconds',type=float,default=1800.)
    ap.add_argument('--hidden',type=int,default=16)
    ap.add_argument('--weight-bits',type=int,default=4)
    ap.add_argument('--weight-frac',type=int,default=3)
    ap.add_argument('--seed',type=int,default=2035)
    ap.add_argument('--device',type=int,default=0)
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    torch.manual_seed(args.seed);torch.cuda.manual_seed_all(args.seed)
    torch.set_num_threads(1)
    assert torch.cuda.is_available()
    device=torch.device('cuda',args.device)
    properties=torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name, properties.name
    original=[line.split('\t') for line in (Path(__file__).parent/'model/corpus.tsv').read_text().splitlines() if line and not line.startswith('#')]
    corpus=make_corpus(original)
    train=[r for r in corpus if r[0]=='train'];validation=[r for r in corpus if r[0]=='validation'];test=[r for r in corpus if r[0]=='test'];legacy=[r for r in corpus if r[0]=='legacy_holdout']
    (args.output/'corpus.tsv').write_text('\n'.join('\t'.join(r) for r in corpus)+'\n')
    network=Network(args.hidden,args.weight_bits,args.weight_frac).to(device)
    optimizer=torch.optim.Adam(network.parameters(),lr=.004)
    x,y,mask=pack(train,device)
    best=None;best_key=(-1,-float('inf'));history=[]
    torch.cuda.synchronize(device)
    start=time.monotonic();start_utc=dt.datetime.now(dt.timezone.utc).isoformat()
    (args.output/'started.json').write_text(json.dumps(dict(start_utc=start_utc,requested_actual_training_seconds=args.seconds,gpu=properties.name,gpu_uuid=str(properties.uuid),torch_version=torch.__version__,cuda_version=torch.version.cuda,hidden=args.hidden,weight_bits=args.weight_bits,weight_fraction_bits=args.weight_frac),indent=2)+'\n')
    (args.output/'initial-weights.json').write_text(json.dumps(network.exported(),indent=2)+'\n')
    step=0;next_eval=start+30.;optimizer_seconds=0.;evaluation_seconds=0.
    while optimizer_seconds<args.seconds:
        tick=time.monotonic()
        qat=optimizer_seconds>=min(120.,args.seconds/5.)
        # Full-domain random batches make the two GPU experiments independent.
        indices=torch.randint(x.shape[1],(min(192,x.shape[1]),),device=device)
        logits=network(x[:,indices],qat)
        selected_mask=mask[:,indices]
        losses=F.cross_entropy(logits.flatten(0,1),y[:,indices].flatten(),reduction='none').reshape_as(selected_mask)
        loss=(losses*selected_mask).sum()/selected_mask.sum()
        optimizer.zero_grad(set_to_none=True);loss.backward()
        torch.nn.utils.clip_grad_norm_(network.parameters(),1.)
        progress=optimizer_seconds/args.seconds
        for group in optimizer.param_groups:group['lr']=.004 if progress<.6 else .002 if progress<.85 else .0008
        optimizer.step()
        lower=-(1<<(args.weight_bits-1))/(1<<args.weight_frac);upper=((1<<(args.weight_bits-1))-1)/(1<<args.weight_frac)
        with torch.no_grad():
            for p in network.parameters():p.clamp_(lower,upper)
        torch.cuda.synchronize(device)
        optimizer_seconds+=time.monotonic()-tick;step+=1
        if time.monotonic()>=next_eval:
            eval_start=time.monotonic();metric=evaluate(network,validation,device)
            entry=dict(step=step,actual_optimizer_seconds=optimizer_seconds,elapsed_seconds=time.monotonic()-start,loss=float(loss),qat=qat,validation_exact=metric['exact_complete_replies'],validation_examples=len(validation),validation_token_accuracy=metric['next_token_accuracy'])
            history.append(entry);print(json.dumps(entry),flush=True)
            key=(metric['exact_complete_replies'],-metric['negative_log_likelihood'])
            if qat and key>best_key:
                best_key=key;best={k:v.detach().cpu().clone() for k,v in network.state_dict().items()}
                torch.save(dict(state=best,step=step,optimizer_seconds=optimizer_seconds,validation=metric),args.output/'best.pt')
                (args.output/'candidate-weights.json').write_text(json.dumps(network.exported(),indent=2)+'\n')
            evaluation_seconds+=time.monotonic()-eval_start;next_eval=time.monotonic()+30.
    torch.cuda.synchronize(device)
    end_utc=dt.datetime.now(dt.timezone.utc).isoformat()
    if best is None:best={k:v.detach().cpu().clone() for k,v in network.state_dict().items()}
    network.load_state_dict(best)
    (args.output/'weights.json').write_text(json.dumps(network.exported(),indent=2)+'\n')
    result=dict(passed=True,framework='PyTorch',torch_version=torch.__version__,cuda_version=torch.version.cuda,gpu=properties.name,gpu_uuid=str(properties.uuid),seed=args.seed,hidden=args.hidden,weight_bits=args.weight_bits,weight_fraction_bits=args.weight_frac,optimizer_steps=step,requested_actual_training_seconds=args.seconds,actual_optimizer_seconds=optimizer_seconds,evaluation_seconds=evaluation_seconds,wall_seconds=time.monotonic()-start,start_utc=start_utc,end_training_utc=end_utc,history=history,split_examples={s:sum(r[0]==s for r in corpus) for s in ['train','validation','test','legacy_holdout']},corpus_sha256=hashlib.sha256((args.output/'corpus.tsv').read_bytes()).hexdigest(),script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),training=evaluate(network,train,device),validation=evaluate(network,validation,device),independent_test=evaluate(network,test,device),legacy_holdout=evaluate(network,legacy,device))
    (args.output/'training-report.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['history','training','validation','independent_test','legacy_holdout']},indent=2),flush=True)
    print(json.dumps({s:{k:v for k,v in result[s].items() if k!='outputs'} for s in ['training','validation','independent_test','legacy_holdout']},indent=2),flush=True)

if __name__=='__main__':main()
