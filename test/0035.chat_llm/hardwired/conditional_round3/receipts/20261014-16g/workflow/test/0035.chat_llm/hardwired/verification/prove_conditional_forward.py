#!/usr/bin/env python3
"""Exact independent Q6 forward and Q4->Q5 warm-start equivalence proof.

Run in the SSH Linux 16 GiB no-swap framework container. CUDA is used only
when the root task explicitly schedules an initial V100 proof window.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import sys
import time

import verify_hardwired as ref

HERE=Path(__file__).resolve().parent
HARDWIRED=HERE.parent
CHAT=HARDWIRED.parent
NAMES=('wx','wh','bh','wo','bo','wp','wc')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scaled(values,multiplier):
    if isinstance(values,list):return [scaled(value,multiplier) for value in values]
    assert type(values) is int
    return values*multiplier


def integer_context(weights,prompt):
    context=[0]*weights['hidden']
    for token in [ref.BOS]+[ref.ALPHABET.index(c) for c in prompt]+[ref.SEP]:
        context,_=ref.step(weights,context,token)
    return context


def integer_natural_reply(weights,prompt):
    context=integer_context(weights,prompt);previous=ref.SEP;tokens=[]
    for position in range(64):
        hidden,_=ref.step(weights,context,previous,position)
        logits=ref.scores(weights,hidden)
        token=max(list(range(27))+[ref.EOS],key=lambda index:logits[index])
        tokens.append(token)
        if token==ref.EOS:break
        previous=token
    return tokens


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trainer',type=Path,default=HARDWIRED/'conditional_round/train_conditional_warmstart.py')
    parser.add_argument('--initial',type=Path,default=CHAT/'model/weights.json')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--device',default='cpu')
    parser.add_argument('--vectors',type=int,default=32)
    args=parser.parse_args()
    limits=dict(memory_max=int(Path('/sys/fs/cgroup/memory.max').read_text()),
                memory_swap_max=int(Path('/sys/fs/cgroup/memory.swap.max').read_text()),
                cgroup=Path('/proc/self/cgroup').read_text().strip())
    assert limits['memory_max']==16*1024**3 and limits['memory_swap_max']==0,limits
    trainer_path=args.trainer.resolve();initial_path=args.initial.resolve()
    sys.path.insert(0,str(HARDWIRED));sys.path.insert(0,str(CHAT));sys.path.insert(0,str(trainer_path.parent))
    import torch
    from model_contract import validate_model
    spec=importlib.util.spec_from_file_location('conditional_trainer_under_proof',trainer_path)
    trainer=importlib.util.module_from_spec(spec);spec.loader.exec_module(trainer)
    torch.set_num_threads(1);torch.backends.cuda.matmul.allow_tf32=False
    device=torch.device(args.device)
    if device.type=='cuda':assert 'V100' in torch.cuda.get_device_properties(device).name
    protected=[Path(__file__).resolve(),trainer_path,initial_path,Path(ref.__file__).resolve(),
               HARDWIRED/'model_contract.py',CHAT/'finetune_context_torch.py',CHAT/'train_model_torch.py']
    before={str(path):sha(path) for path in protected}
    initial=json.loads(initial_path.read_text());h=initial['hidden']
    assert h==16 and initial['weight_bits']==5 and initial['weight_fraction_bits']==4
    validate_model(initial)
    assert initial['wc']!=initial['wh'],'The fixture must distinguish the accepted independent context bank'
    rng=random.Random(0xC0516)
    vectors=[[0]*h,[-64]*h,[63]*h,[63 if i%2 else -64 for i in range(h)],[-64 if i%2 else 63 for i in range(h)]]
    for index in range(h):
        for value in (-64,63):
            vector=[0]*h;vector[index]=value;vectors.append(vector)
    vectors.extend([[rng.randrange(-64,64) for _ in range(h)] for _ in range(args.vectors)])
    prompts=['hi','hello','bye','thanks','how are you','','a',' ','z','who are you','what is your name']
    prompts.extend(''.join(rng.choice(ref.ALPHABET) for _ in range(rng.randrange(1,40))) for _ in range(21))
    lengths=torch.tensor([len(prompt) for prompt in prompts],device=device)
    sequences=[[ref.BOS]+[ref.ALPHABET.index(c) for c in prompt]+[ref.SEP] for prompt in prompts]
    inputs=torch.zeros(max(map(len,sequences)),len(prompts),dtype=torch.long,device=device)
    for column,sequence in enumerate(sequences):inputs[:len(sequence),column]=torch.tensor(sequence,device=device)
    h_tensor=torch.tensor(vectors,dtype=torch.float32,device=device)/64
    initial_expected=[integer_natural_reply(initial,prompt) for prompt in prompts]
    profiles=[];started=time.monotonic()
    for bits,fraction,multiplier in ((5,4,1),(6,5,2)):
        torch.manual_seed(0x541+bits)
        promoted=trainer.promoted_initial(initial,bits,fraction)
        assert promoted['hidden']==h and promoted['hidden_scale']==64
        assert promoted['weight_bits']==bits and promoted['weight_fraction_bits']==fraction and promoted['weight_scale']==1<<fraction
        for name in NAMES:assert promoted[name]==scaled(initial[name],multiplier),(name,'lossy precision promotion')
        network=trainer.Network(promoted,3,bits,fraction).to(device)
        exported=network.exported();validate_model(exported)
        for name in NAMES:assert exported[name]==promoted[name],(name,'initialization/export mismatch')
        assert exported['wc']==scaled(initial['wc'],multiplier)
        assert not any('auxiliary' in name for name in exported),'Training-only auxiliary classifier leaked into deployment'
        initial_hidden_checks=initial_logit_checks=0
        with torch.no_grad():
            effective=network.effective(True)
            for previous in range(30):
                tokens=torch.full((len(vectors),),previous,dtype=torch.long,device=device)
                for position in range(64):
                    actual_hidden,actual_logits=network.decode(h_tensor,tokens,position,effective,True)
                    old=[ref.step(initial,vector,previous,position)[0] for vector in vectors]
                    expected=[ref.step(exported,vector,previous,position)[0] for vector in vectors]
                    assert expected==old,'Doubled coefficients changed Q6 activation'
                    expected_hidden=torch.tensor(expected,dtype=torch.float32,device=device)
                    expected_logits=torch.tensor([ref.scores(exported,vector) for vector in expected],dtype=torch.float32,device=device)
                    assert torch.equal(actual_hidden*64,expected_hidden),(bits,previous,position,'hidden')
                    assert torch.equal(actual_logits*(64*(1<<fraction)),expected_logits),(bits,previous,position,'logits')
                    assert all(ref.scores(exported,new)==[score*multiplier for score in ref.scores(initial,old)] for new,old in zip(expected,old))
                    initial_hidden_checks+=len(vectors)*h;initial_logit_checks+=len(vectors)*30
            context=network.encode(inputs,lengths,effective,True)
            expected_context=torch.tensor([integer_context(exported,prompt) for prompt in prompts],dtype=torch.float32,device=device)
            assert torch.equal(context*64,expected_context),'Inherited encoder does not consume BOS/prompt/SEP exactly'
            previous=torch.full((len(prompts),),ref.SEP,dtype=torch.long,device=device)
            actual_replies=[[] for _ in prompts];done=[False]*len(prompts)
            for position in range(64):
                hidden,logits=network.decode(context,previous,position,effective,True)
                logits[:,ref.SEP]=float('-inf');logits[:,ref.BOS]=float('-inf')
                previous=logits.argmax(-1)
                for index,token in enumerate(previous.cpu().tolist()):
                    if not done[index]:
                        actual_replies[index].append(token);done[index]=token==ref.EOS
                if all(done):break
            assert actual_replies==initial_expected,'Natural warm-start greedy output changed'
        # Random full-range coefficients exercise new odd Q5 values rather
        # than proving only the even initial Q4 tensor embedded in Q5.
        lower,upper=-(1<<(bits-1)),(1<<(bits-1))-1
        with torch.no_grad():
            for name in NAMES:
                parameter=getattr(network,name)
                integers=torch.randint(lower,upper+1,parameter.shape,device=device)
                parameter.copy_(integers.float()/(1<<fraction))
            network.wx[0,0]=lower/(1<<fraction);network.wx[1,0]=upper/(1<<fraction)
        random_weights=network.exported();validate_model(random_weights)
        random_hidden_checks=random_logit_checks=0;negative_half=positive_half=saturate_low=saturate_high=0
        with torch.no_grad():
            effective=network.effective(True)
            for previous in range(30):
                tokens=torch.full((len(vectors),),previous,dtype=torch.long,device=device)
                for position in range(64):
                    actual_hidden,actual_logits=network.decode(h_tensor,tokens,position,effective,True)
                    expected=[]
                    for vector in vectors:
                        values,accumulator=ref.step(random_weights,vector,previous,position);expected.append(values)
                        negative_half+=sum(value<0 and value%(1<<fraction)==1<<(fraction-1) for value in accumulator)
                        positive_half+=sum(value>=0 and value%(1<<fraction)==1<<(fraction-1) for value in accumulator)
                        saturate_low+=sum((value+(1<<(fraction-1)))//(1<<fraction)<-64 for value in accumulator)
                        saturate_high+=sum((value+(1<<(fraction-1)))//(1<<fraction)>63 for value in accumulator)
                    expected_hidden=torch.tensor(expected,dtype=torch.float32,device=device)
                    expected_logits=torch.tensor([ref.scores(random_weights,vector) for vector in expected],dtype=torch.float32,device=device)
                    assert torch.equal(actual_hidden*64,expected_hidden),(bits,previous,position,'random hidden')
                    assert torch.equal(actual_logits*(64*(1<<fraction)),expected_logits),(bits,previous,position,'random logits')
                    random_hidden_checks+=len(vectors)*h;random_logit_checks+=len(vectors)*30
            # Forward's time/batch position bits must agree with decode's scalar
            # positions and per-example positions, including 0 and 63.
            positions=torch.arange(len(vectors),device=device)%64
            tokens=torch.arange(len(vectors),device=device)%30
            batch_hidden,batch_logits=network.decode(h_tensor,tokens,positions,effective,True)
            batch_expected=[ref.step(random_weights,vector,int(token),int(position))[0]
                            for vector,token,position in zip(vectors,tokens.cpu().tolist(),positions.cpu().tolist())]
            assert torch.equal(batch_hidden*64,torch.tensor(batch_expected,dtype=torch.float32,device=device))
            assert torch.equal(batch_logits*(64*(1<<fraction)),torch.tensor([ref.scores(random_weights,vector) for vector in batch_expected],dtype=torch.float32,device=device))
            position_bits=((torch.arange(inputs.shape[0],device=device)[:,None,None]>>torch.arange(6,device=device))&1).float().expand(-1,len(prompts),-1)
            result=network(inputs,lengths,position_bits,True)
            forward_logits=result[0] if isinstance(result,tuple) else result
            random_context=network.encode(inputs,lengths,effective,True)
            expected_context=[integer_context(random_weights,prompt) for prompt in prompts]
            assert torch.equal(random_context*64,torch.tensor(expected_context,dtype=torch.float32,device=device))
            for time_index in range(inputs.shape[0]):
                expected=[ref.step(random_weights,vector,int(token),time_index)[0]
                          for vector,token in zip(expected_context,inputs[time_index].cpu().tolist())]
                expected_logits=torch.tensor([ref.scores(random_weights,vector) for vector in expected],dtype=torch.float32,device=device)
                assert torch.equal(forward_logits[time_index]*(64*(1<<fraction)),expected_logits),'Teacher-forced forward differs from independent conditional decoder'
        profiles.append(dict(weight_bits=bits,weight_fraction_bits=fraction,promotion_multiplier=multiplier,
                             all_seven_initial_tensors_exact=True,independent_context_bank_preserved=True,
                             natural_greedy_initial_replies_equal=True,greedy_prompts=len(prompts),
                             initial_hidden_checks=initial_hidden_checks,initial_logit_checks=initial_logit_checks,
                             random_hidden_checks=random_hidden_checks,random_logit_checks=random_logit_checks,
                             negative_half_ties=negative_half,positive_half_ties=positive_half,
                             saturate_low=saturate_low,saturate_high=saturate_high))
    after={str(path):sha(path) for path in protected};assert before==after,'Warm-start proof sources changed'
    report=dict(passed=True,scope='Exact initial equivalence and full-range conditional QAT forward; no optimizer work or quality-improvement claim',
                device=str(device),torch_version=torch.__version__,vectors=len(vectors),previous_token_coverage=list(range(30)),position_coverage=list(range(64)),
                profiles=profiles,sources_sha256=after,seconds=round(time.monotonic()-started,3),**limits)
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'passed':True,'device':str(device),'seconds':report['seconds'],'profiles':profiles,'output':str(args.output)},indent=2))


if __name__=='__main__':main()
