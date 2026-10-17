#!/usr/bin/env python3
"""Prove the distilled student's QAT forward against independent integers.

Run in the SSH Linux 16 GiB no-swap framework container; this does not train a model
or consume the optimizer-time budget. All comparisons are exact, never tolerant.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import random
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/'distillation'))
sys.path.insert(0,str(ROOT))
from train_distilled_tiny import Network, NAMES
from model_contract import validate_model
from verify_hardwired import ALPHABET, BOS, SEP, EOS, step, scores
import torch


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def natural_integer_reply(weights,prompt):
    hidden=[0]*weights['hidden']
    for token in [BOS]+[ALPHABET.index(c) for c in prompt]+[SEP]:
        hidden,_=step(weights,hidden,token)
    result=[]
    for _ in range(64):
        logits=scores(weights,hidden)
        token=max(list(range(27))+[EOS],key=lambda index:logits[index])
        result.append(token)
        if token==EOS:
            break
        hidden,_=step(weights,hidden,token)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--device',default='cpu',help='cpu or a V100 CUDA device')
    parser.add_argument('--vectors',type=int,default=1024)
    args=parser.parse_args()
    torch.set_num_threads(1)
    torch.backends.cuda.matmul.allow_tf32=False
    device=torch.device(args.device)
    if device.type=='cuda':
        assert 'V100' in torch.cuda.get_device_properties(device).name
    protected=[Path(__file__).resolve(),ROOT/'distillation/train_distilled_tiny.py',
               ROOT/'model_contract.py',HERE/'verify_hardwired.py',ROOT.parent/'train_model_torch.py']
    before={str(path):digest(path) for path in protected}
    started=time.monotonic()
    reports=[]
    for hidden,fixed_diagonal in ((h,diagonal) for h in (16,24,32) for diagonal in (3,4)):
        torch.manual_seed(0x3516+hidden)
        network=Network(hidden,3,2,4,8,fixed_diagonal,7,2045).to(device)
        with torch.no_grad():
            for name in NAMES:
                getattr(network,name).uniform_(-1.,.75)
            # Exact boundary values exercise both learned signed endpoints.
            network.wx[0,0]=-1.
            network.wx[1,0]=.75
            network.bh[0]=-.125
        weights=network.exported()
        contract=validate_model(weights)
        assert contract['fixed_residual_diagonal']==fixed_diagonal
        assert contract['learned_weight_bits']==3 and contract['effective_weight_bits']==(3 if fixed_diagonal==3 else 4)
        assert all(weights['wh'][index][index]==fixed_diagonal for index in range(hidden))
        assert torch.equal(network.wh_mask.diag(),torch.zeros(hidden,device=device))
        assert all(sum(weights['wh'][source][destination]!=0 for source in range(hidden))<=4 for destination in range(hidden))
        assert all(sum(weights['wo'][source][destination]!=0 for source in range(hidden))<=8 for destination in range(30))
        assert not any('auxiliary' in key for key in weights)
        rng=random.Random(0xC5D+hidden)
        vectors=[[rng.randrange(-64,64) for _ in range(hidden)] for _ in range(args.vectors)]
        vectors += [[0]*hidden,[-64]*hidden,[63]*hidden,
                    [63 if index%2 else -64 for index in range(hidden)],
                    [-64 if index%2 else 63 for index in range(hidden)]]
        h_tensor=torch.tensor(vectors,dtype=torch.float32,device=device)/64
        effective=network.effective(True)
        checked=score_checks=0
        low=high=negative_half=positive_half=0
        with torch.no_grad():
            for token in range(30):
                actual=network.step(h_tensor,torch.full((len(vectors),),token,dtype=torch.long,device=device),effective,True)
                expected=[]
                for vector in vectors:
                    values,acc=step(weights,vector,token)
                    expected.append(values)
                    low+=sum((value+2)//4 < -64 for value in acc)
                    high+=sum((value+2)//4 > 63 for value in acc)
                    negative_half+=sum(value<0 and value%4==2 for value in acc)
                    positive_half+=sum(value>=0 and value%4==2 for value in acc)
                expected_tensor=torch.tensor(expected,dtype=torch.float32,device=device)
                assert torch.equal(actual*64,expected_tensor),(hidden,token,'hidden mismatch')
                checked+=len(vectors)*hidden
                logits=actual@effective[3]+effective[4]
                expected_scores=torch.tensor([scores(weights,vector) for vector in expected],dtype=torch.float32,device=device)
                assert torch.equal(logits*256,expected_scores),(hidden,token,'logit mismatch')
                score_checks+=len(vectors)*30
        prompts=['hi','hello','bye','thanks','how are you','', 'a', 'z']
        prompts += [''.join(rng.choice(ALPHABET) for _ in range(rng.randrange(1,24))) for _ in range(24)]
        replies=[]
        with torch.no_grad():
            for prompt in prompts:
                state=torch.zeros(1,hidden,device=device)
                for token in [BOS]+[ALPHABET.index(c) for c in prompt]+[SEP]:
                    state=network.step(state,torch.tensor([token],device=device),effective,True)
                actual_tokens=[]
                for _ in range(64):
                    logits=state@effective[3]+effective[4]
                    logits[:,SEP]=float('-inf');logits[:,BOS]=float('-inf')
                    token=int(logits.argmax(-1).item())
                    actual_tokens.append(token)
                    if token==EOS:
                        break
                    state=network.step(state,torch.tensor([token],device=device),effective,True)
                expected_tokens=natural_integer_reply(weights,prompt)
                assert actual_tokens==expected_tokens,(hidden,prompt,'greedy mismatch')
                replies.append({'prompt':prompt,'tokens':actual_tokens})
        gradient_cases=[]
        for sign in (-1,1):
            with torch.no_grad():
                network.wh.fill_(.75);network.wx.fill_(-1. if sign<0 else .75)
                network.bh.fill_(-1. if sign<0 else .75)
            network.zero_grad(set_to_none=True)
            state=torch.full((2,hidden),-1. if sign<0 else 63./64.,device=device,requires_grad=True)
            result=network.step(state,torch.tensor([0,1],device=device),network.effective(True),True)
            assert torch.equal(result*64,torch.full_like(result,-64. if sign<0 else 63.))
            result.sum().backward()
            assert torch.isfinite(state.grad).all() and (state.grad!=0).all()
            assert torch.equal(network.wh.grad.diag(),torch.zeros(hidden,device=device))
            gradient_cases.append({'sign':sign,'finite_nonzero_hidden_gradient':True,'fixed_diagonal_gradient_zero':True})
        reports.append({'hidden':hidden,'fixed_residual_diagonal':fixed_diagonal,'fixed_residual_value':fixed_diagonal/4,
                        'hidden_value_checks':checked,'logit_value_checks':score_checks,
                        'greedy_generations':len(prompts),'integer_contract':contract,
                        'saturate_low':low,'saturate_high':high,'negative_half_ties':negative_half,
                        'positive_half_ties':positive_half,'gradient_cases':gradient_cases,
                        'replies':replies})
    after={str(path):digest(path) for path in protected}
    assert before==after,'student source changed while proving forward semantics'
    report={'passed':True,'scope':'Independent exact integer QAT forward; pretraining random tensors, not a quality result',
            'torch_version':torch.__version__,'device':str(device),'cases':reports,
            'seconds':round(time.monotonic()-started,3),'scripts_sha256':after,
            'cgroup':Path('/proc/self/cgroup').read_text().strip()}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'passed':True,'hidden_value_checks':sum(row['hidden_value_checks'] for row in reports),
                      'logit_value_checks':sum(row['logit_value_checks'] for row in reports),
                      'greedy_generations':sum(row['greedy_generations'] for row in reports),'output':str(args.output)}))


if __name__=='__main__':
    main()
