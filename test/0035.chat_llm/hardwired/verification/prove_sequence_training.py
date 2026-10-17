#!/usr/bin/env python3
"""Independent sequence-objective/gradient proof, without optimizer steps."""
from __future__ import annotations
import argparse,hashlib,importlib.util,json,sys,time
from pathlib import Path
import torch

HERE=Path(__file__).resolve().parent
CHAT=HERE.parent.parent
HARDWIRED=HERE.parent
LEGAL=list(range(27))+[28]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def close(actual,expected,label):
    assert torch.allclose(actual,expected,atol=1.e-10,rtol=1.e-10),label


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trainer',type=Path,default=HARDWIRED/'conditional_round3/train_sequence_warmstart.py')
    parser.add_argument('--initial',type=Path,default=CHAT/'model/weights.json')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--device',default='cpu')
    args=parser.parse_args()
    limits=dict(memory_max=int(Path('/sys/fs/cgroup/memory.max').read_text()),memory_swap_max=int(Path('/sys/fs/cgroup/memory.swap.max').read_text()),cgroup=Path('/proc/self/cgroup').read_text().strip())
    assert limits['memory_max']==17179869184 and limits['memory_swap_max']==0
    if args.output.exists():raise FileExistsError('Preserve previous proof receipts')
    trainer_path=args.trainer.resolve()
    sys.path.insert(0,str(trainer_path.parent))
    spec=importlib.util.spec_from_file_location('sequence_trainer_under_proof',trainer_path)
    trainer=importlib.util.module_from_spec(spec);spec.loader.exec_module(trainer)
    torch.set_num_threads(1);torch.manual_seed(0x53016);torch.backends.cuda.matmul.allow_tf32=False
    device=torch.device(args.device)
    if device.type=='cuda':assert 'V100' in torch.cuda.get_device_properties(device).name
    paths=[Path(__file__).resolve(),trainer_path,args.initial.resolve(),
        HARDWIRED/'conditional_round3/resource_guard_sequence.py',HARDWIRED/'conditional_round/train_conditional_warmstart.py',
        HARDWIRED/'conditional_round/resource_guard_conditional.py',HARDWIRED/'distillation/resource_guard.py',
        HERE/'verify_hardwired.py',HERE/'prove_conditional_forward.py',
        HARDWIRED/'model_contract.py',CHAT/'finetune_context_torch.py',CHAT/'train_model_torch.py']
    before={str(p):sha(p) for p in paths}
    initial=json.loads(args.initial.read_text());promoted=trainer.promoted_initial(initial)
    started=time.monotonic();legal_tensor=torch.tensor(LEGAL,device=device)
    assert trainer.prior.base.SEP==27 and trainer.prior.base.EOS==28 and trainer.prior.base.BOS==29
    # Variable prompt/reply lengths include immediate EOS, premature EOS,
    # missing EOS, the63-visible+EOS boundary, and unscored padding errors.
    rows=[('train','', ''),('train','a','a'),('train','abc','ab'),('train','z'*48,'abc'),
          ('train','hi','hello'),('train','b'*7,'a'*63),('train','q'*48,'hello friend'),('train','m','bye')]
    x,y,mask,lengths,bits=trainer.prior.pack(rows,device)
    raw=torch.zeros((*x.shape,30),dtype=torch.float64,device=device)
    raw.scatter_(2,y[...,None],5.)
    raw[...,27]=100.;raw[...,29]=101.
    first,errors=trainer.first_error_cache(raw,y,mask,lengths)
    assert not bool(errors.any()) and torch.equal(first,lengths+1),'Natural correctEOS or forbidden-token exclusion'
    altered=raw.clone()
    for column,position,token in ((1,0,28),(2,2,0),(3,1,25),(5,63,1),(6,4,28),(7,1,0)):
        timestep=int(lengths[column])+1+position
        altered[timestep,column,token]=12.
    # Padding is intentionally wrong but must never enter the error cache.
    altered[0,:,0]=999.
    for column in range(len(rows)):
        after_eos=int(torch.nonzero(mask[:,column]).flatten()[-1])+1
        if after_eos<x.shape[0]:altered[after_eos,column,1]=999.
    first,errors=trainer.first_error_cache(altered,y,mask,lengths)
    expected=[];flags=[]
    for column in range(len(rows)):
        valid=[t for t in range(x.shape[0]) if mask[t,column]]
        wrong=[t for t in valid if LEGAL[int(altered[t,column,legal_tensor].argmax())]!=int(y[t,column])]
        expected.append(wrong[0] if wrong else int(lengths[column])+1);flags.append(bool(wrong))
    assert torch.equal(first,torch.tensor(expected,device=device)) and torch.equal(errors,torch.tensor(flags,device=device))
    assert int(first[1]-lengths[1]-1)==0 and int(first[5]-lengths[5]-1)==63
    # Independently loop over sequences/time/allowed classes. CE deliberately
    # uses30classes; hinge and preservation KL deliberately use28 legal IDs.
    reference=torch.randn((*x.shape,28),dtype=torch.float64,device=device).softmax(-1)
    keep_rows=torch.tensor([True,False,True,False,True,False,False,True],device=device)
    objective_checks=0
    for profile in ('output_only','trust_region'):
        scores=altered.detach().clone().requires_grad_(True)
        actual=trainer.sequence_objective(scores,y,mask,first,errors,reference,keep_rows,profile)
        ce_rows=[];hinges=[];kl_rows=[]
        for column in range(len(rows)):
            valid=[t for t in range(x.shape[0]) if mask[t,column]]
            ce_rows.append(torch.stack([torch.logsumexp(scores[t,column],0)-scores[t,column,y[t,column]] for t in valid]).mean())
            if flags[column]:
                t=expected[column];target=int(y[t,column]);other=[token for token in LEGAL if token!=target]
                hinges.append(torch.relu(.1+scores[t,column,other].max()-scores[t,column,target]))
            if profile=='output_only' and keep_rows[column]:
                values=[]
                for t in valid:
                    log_q=scores[t,column,legal_tensor]-torch.logsumexp(scores[t,column,legal_tensor],0)
                    p=reference[t,column]
                    values.append((p*(p.log()-log_q)).sum())
                kl_rows.append(torch.stack(values).mean())
        expected_loss=(torch.stack(ce_rows).mean(),torch.stack(hinges).mean(),torch.stack(kl_rows).mean() if kl_rows else scores.sum()*0)
        for i,(a,b) in enumerate(zip(actual,expected_loss)):close(a,b,profile+str(i));objective_checks+=1
        coefficients=(1.,.2,.05 if profile=='output_only' else 0.)
        actual_gradient=torch.autograd.grad(sum(c*l for c,l in zip(coefficients,actual)),scores,retain_graph=True)[0]
        expected_gradient=torch.autograd.grad(sum(c*l for c,l in zip(coefficients,expected_loss)),scores)[0]
        close(actual_gradient,expected_gradient,profile+'independent objective gradient')
        assert torch.isfinite(actual_gradient).all()
    zero_ce,zero_hinge,zero_keep=trainer.sequence_objective(raw,y,mask,lengths+1,torch.zeros_like(errors),reference,torch.zeros_like(keep_rows),'output_only')
    assert torch.isfinite(zero_ce) and zero_hinge==0 and zero_keep==0
    profiles=[]
    for profile in ('output_only','trust_region'):
        net=trainer.Network(promoted,profile).to(device)
        assert {name for name,_ in net.named_parameters()}==set(trainer.NAMES),'Auxiliary head remains trainable'
        trainable={name for name,p in net.named_parameters() if p.requires_grad}
        assert trainable==({'wo','bo'} if profile=='output_only' else set(trainer.NAMES))
        assert sum(p.numel() for p in net.parameters() if p.requires_grad)==(510 if profile=='output_only' else 1614)
        # Exact Q6 forward across every possible ACC17 preactivation grid point.
        codes=torch.arange(-65536,65536,device=device,dtype=torch.float32)
        pre=(codes/2048).requires_grad_(True)
        clipped_codes=(codes/32+.5).floor().clamp(-64,63)
        activated=net.activate(pre,True)
        assert torch.equal(activated*64,clipped_codes),'Clipping/rounding forward changed'
        activated.sum().backward()
        expected_derivative=torch.ones_like(pre) if profile=='trust_region' else ((pre>=-1)&(pre<=63/64)).float()
        assert torch.equal(pre.grad,expected_derivative),'Saturation derivative profile incorrect'
        huge=torch.tensor([-1.e20,-1.e10,1.e10,1.e20],device=device,requires_grad=True)
        robust=net.activate(huge,True)
        assert torch.equal(robust*64,torch.tensor([-64.,-64.,63.,63.],device=device)),'Large finite saturation cancelled forward values'
        robust.sum().backward()
        assert torch.equal(huge.grad,torch.ones_like(huge) if profile=='trust_region' else torch.zeros_like(huge))
        cached_features=net.hidden_features(x,lengths,bits,True).detach()
        logits,aux=net(x,lengths,bits,True);assert aux is None
        assert torch.equal(net.output_logits(cached_features,True),logits),'Initial feature cache changed forward'
        indices,has_error=trainer.first_error_cache(logits,y,mask,lengths)
        ce,hinge,keep=trainer.sequence_objective(logits,y,mask,indices,has_error,logits.detach().index_select(-1,legal_tensor).softmax(-1),~has_error,profile)
        anchor=net.anchor_loss();assert anchor==0
        total=ce+.2*hinge+(.05*keep if profile=='output_only' else .001*anchor)
        total.backward()
        gradients={name:p.grad for name,p in net.named_parameters()}
        assert all(g is None or torch.isfinite(g).all() for g in gradients.values()),'Full48-character encoder BPTT not finite'
        if profile=='trust_region':
            assert gradients['wh'] is not None and float(gradients['wh'].double().norm())>0
            assert gradients['wc'] is not None and float(gradients['wc'].double().norm())>0
        else:assert all(gradients[name] is None for name in set(trainer.NAMES)-{'wo','bo'})
        finite,norm=trainer.safe_clip_gradients([p for p in net.parameters() if p.requires_grad])
        assert finite and norm>0
        clipped_norm=torch.stack([g.double().norm() for g in gradients.values() if g is not None]).norm()
        assert torch.isfinite(clipped_norm) and float(clipped_norm)<=1.00001
        with torch.no_grad():
            for name,p in net.named_parameters():
                if p.requires_grad:
                    signs=torch.where(torch.arange(p.numel(),device=device).reshape(p.shape)%2==0,1.,-1.)
                    p.copy_(getattr(net,'initial_'+name)+50*signs)
        net.project();exported=net.exported()
        for name in trainer.NAMES:
            data=torch.tensor(exported[name],device=device)
            base=torch.tensor(promoted[name],device=device)
            assert data.min()>=-32 and data.max()<=31
            if profile=='trust_region':assert ((data-base).abs()<=1).all(),name
            elif name not in ('wo','bo'):assert torch.equal(data,base),name
        independent_anchor=torch.stack([((getattr(net,n)-getattr(net,'initial_'+n))*32).square().mean() for n in trainer.NAMES]).mean()
        assert torch.equal(net.anchor_loss(),independent_anchor)
        if profile=='output_only':
            changed_logits,_=net(x,lengths,bits,True)
            assert torch.equal(net.output_logits(cached_features,True),changed_logits),'Changed head makes frozen feature cache stale'
            assert torch.equal(net.hidden_features(x,lengths,bits,True),cached_features),'Frozen five tensors changed cached features'
        else:
            anchor_gradients=torch.autograd.grad(net.anchor_loss(),[getattr(net,n) for n in trainer.NAMES])
            for name,gradient in zip(trainer.NAMES,anchor_gradients):
                parameter=getattr(net,name)
                reference_gradient=2*1024*(parameter-getattr(net,'initial_'+name))/(7*parameter.numel())
                assert torch.allclose(gradient,reference_gradient,atol=1.e-6,rtol=1.e-6),'Independent anchor gradient'
            # The first character appears nowhere else in this isolated row.
            # Its Wx gradient therefore proves the50-step encoder graph reaches
            # the first prompt token rather than merely the short rows above.
            long_net=trainer.Network(promoted,profile).to(device)
            lx,ly,lmask,llengths,lbits=trainer.prior.pack([('train','q'+'z'*47,'a')],device)
            lscores,_=long_net(lx,llengths,lbits,True)
            long_loss=((torch.logsumexp(lscores,-1)-lscores.gather(-1,ly[...,None]).squeeze(-1))*lmask).sum()/lmask.sum()
            long_loss.backward()
            first_token=trainer.prior.base.ALPHABET.index('q')
            assert float(long_net.wx.grad[first_token].double().norm())>0,'Long encoder gradient was truncated before first unique character'
            assert all(p.grad is None or torch.isfinite(p.grad).all() for p in long_net.parameters()),'Isolated long-prompt gradients nonfinite'
        profiles.append(dict(profile=profile,trainable_parameters=510 if profile=='output_only' else 1614,
            exact_activation_checks=131076,activation_derivative_exact=True,large_finite_saturation_forward_exact=True,full_prompt_encoder_length=48,
            full_bptt_finite=True,gradient_norm_before_clip=norm,gradient_norm_after_clip=float(clipped_norm),
            projection_global_range_passed=True,projection_integer_quantum_bound=1 if profile=='trust_region' else None,
            five_nonoutput_tensors_frozen=profile=='output_only',
            head_feature_cache_exact_before_and_after_changed_head=profile=='output_only',
            anchor_gradient_independently_checked=profile=='trust_region',
            isolated_long_prompt_first_unique_token_gradient_checked=profile=='trust_region'))
    # Deliberately overflow an ordinary FP32 squared norm without overflowing
    # the actual finite gradients. Safe clipping must retain nonzero values.
    p=torch.nn.Parameter(torch.zeros(2,device=device));p.grad=torch.tensor([1.e20,-1.e20],device=device)
    assert torch.isinf(p.grad.norm())
    finite,norm=trainer.safe_clip_gradients([p]);assert finite and torch.isfinite(p.grad).all() and bool((p.grad!=0).all())
    assert abs(float(p.grad.double().norm())-1)<1.e-5
    p.grad=torch.tensor([float('inf'),1.],device=device)
    finite,_=trainer.safe_clip_gradients([p]);assert not finite,'Nonfinite gradient must abort before optimizer'
    assert all(sha(Path(p))==digest for p,digest in before.items())
    report=dict(passed=True,scope='Synthetic exact-forward/objective/full-encoder gradient/projection proof; zero optimizer steps, no train/val/heldout evaluation',
        device=str(device),torch_version=torch.__version__,cuda_version=torch.version.cuda,
        gpu=torch.cuda.get_device_properties(device).name if device.type=='cuda' else None,
        gpu_uuid=str(torch.cuda.get_device_properties(device).uuid) if device.type=='cuda' else None,
        profiles=profiles,legal_reply_token_ids=LEGAL,
        first_error_eos_early_late_correct_and_63_boundary=True,forbidden_sep_bos_excluded=True,
        objective_value_checks=objective_checks,objective_gradient_equivalence=True,
        float64_gradient_norm_overflow_guard=True,nonfinite_gradient_abort=True,optimizer_steps=0,
        sources_sha256=before,seconds=round(time.monotonic()-started,3),**limits)
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True,output=str(args.output),sha256=sha(args.output),profiles=profiles,seconds=report['seconds'])))


if __name__=='__main__':main()
