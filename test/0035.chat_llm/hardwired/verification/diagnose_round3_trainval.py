#!/usr/bin/env python3
"""Read-only TRAIN/validation diagnostics; no heldout metrics or optimizer."""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict
import hashlib,importlib.util,json,sys,time
from pathlib import Path
import torch
import torch.nn.functional as F

ROOT=Path(__file__).resolve().parents[2]
TRAINER=ROOT/'hardwired/conditional_round/train_conditional_warmstart.py'
sys.path.insert(0,str(TRAINER.parent))
spec=importlib.util.spec_from_file_location('frozen_round2_diagnostic_trainer',TRAINER)
trainer=importlib.util.module_from_spec(spec);spec.loader.exec_module(trainer)


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def rows_only(path,allowed):
    # Skip heldout row bodies: only the split prefix is inspected for filtering.
    return [tuple(line.split('\t')) for line in path.read_text().splitlines()
            if line.split('\t',1)[0] in allowed]


@torch.no_grad()
def diagnose(net,rows):
    x,y,mask,lengths,bits=trainer.prior.pack(rows,torch.device('cpu'))
    weights=net.effective(True)
    hidden=torch.zeros(len(rows),16)
    encoder_low=encoder_high=encoder_total=0
    for t in range(int(lengths.max())+2):
        active=t<=lengths+1
        pre=hidden@weights[1]+weights[0][x[t]]+weights[2]
        used=pre[active]
        encoder_low+=int((used< -1).sum());encoder_high+=int((used>63/64).sum());encoder_total+=used.numel()
        following=net.activate(pre,True)
        hidden=torch.where(active[:,None],following,hidden)
    context=hidden
    pre=(context@weights[6])[None,:,:]+weights[0][x]+weights[2]+bits@weights[5]
    active=mask.bool();used=pre[active]
    decoded=net.activate(pre,True)
    raw=decoded@weights[3]+weights[4]
    losses=F.cross_entropy(raw.flatten(0,1),y.flatten(),reduction='none').reshape_as(mask)
    scores=raw.clone();scores[:,:,trainer.base.SEP]=float('-inf');scores[:,:,trainer.base.BOS]=float('-inf')
    prediction=scores.argmax(-1)
    raw_prediction=raw.argmax(-1)
    complete=((prediction==y)|~active).all(0)
    first_errors=Counter();eos_false=0;first_margins=[]
    for b in range(len(rows)):
        positions=torch.nonzero(active[:,b]).flatten()
        wrong=positions[prediction[positions,b]!=y[positions,b]]
        if len(wrong):
            t=int(wrong[0]);first_errors[t-int(lengths[b])-1]+=1
            eos_false+=int(prediction[t,b]==trainer.base.EOS and y[t,b]!=trainer.base.EOS)
            first_margins.append(float(scores[t,b,y[t,b]]-scores[t,b,prediction[t,b]]))
    preceding=torch.full((len(rows),),trainer.base.SEP)
    done=torch.zeros(len(rows),dtype=torch.bool);tokens=[]
    for p in range(64):
        _,out=net.decode(context,preceding,p,weights,True)
        out[:,trainer.base.SEP]=float('-inf');out[:,trainer.base.BOS]=float('-inf')
        token=out.argmax(-1)
        tokens.append(torch.where(done,torch.full_like(token,trainer.base.EOS),token))
        done|=token==trainer.base.EOS;preceding=token
    replies=torch.stack(tokens).T.tolist();exact=nonterminal=0;outputs=[]
    for (_,prompt,expected),reply in zip(rows,replies):
        ended=trainer.base.EOS in reply
        visible=reply[:reply.index(trainer.base.EOS)] if ended else reply
        text=''.join(trainer.base.ALPHABET[t] for t in visible if t<27)
        exact+=int(ended and text==expected);nonterminal+=int(not ended)
        if len(outputs)<8 and text!=expected:outputs.append(dict(prompt=prompt,expected=expected,actual=text,terminated=ended))
    assert int(complete.sum())==exact,'TF complete paths must equal deterministic greedy exact replies'
    contexts=defaultdict(Counter)
    for row,c in zip(rows,(context*64).int().tolist()):contexts[tuple(c)][row[2]]+=1
    collision_examples=sum(sum(group.values()) for group in contexts.values() if len(group)>1)
    collision_bound=sum(max(group.values()) for group in contexts.values())
    probs=raw.softmax(-1)
    forbidden=((probs[:,:,trainer.base.SEP]+probs[:,:,trainer.base.BOS])*mask).sum()/mask.sum()
    return dict(examples=len(rows),reply_tokens=int(mask.sum()),teacher_forced_token_accuracy=float(((prediction==y)*mask).sum()/mask.sum()),
        raw_30class_tf_accuracy=float(((raw_prediction==y)*mask).sum()/mask.sum()),teacher_forced_complete=int(complete.sum()),greedy_exact=exact,
        greedy_natural_nonterminal=nonterminal,negative_log_likelihood=float((losses*mask).sum()/mask.sum()),
        per_sequence_normalized_nll=float(((losses*mask).sum(0)/mask.sum(0)).mean()),
        first_error_positions=dict(sorted(first_errors.items())),false_eos_at_first_error=eos_false,
        mean_wrong_first_target_margin=sum(first_margins)/len(first_margins) if first_margins else 0,
        encoder_preactivations=encoder_total,encoder_gradient_dead_low=encoder_low,encoder_gradient_dead_high=encoder_high,
        encoder_gradient_dead_fraction=(encoder_low+encoder_high)/encoder_total,
        decoder_preactivations=used.numel(),decoder_gradient_dead_low=int((used< -1).sum()),decoder_gradient_dead_high=int((used>63/64).sum()),
        decoder_gradient_dead_fraction=float(((used< -1)|(used>63/64)).float().mean()),
        final_context_endpoint_fraction=float(((context==-1)|(context==63/64)).float().mean()),
        distinct_contexts=len(contexts),different_reply_context_collision_examples=collision_examples,context_only_max_exact_upper_bound=collision_bound,
        mean_forbidden_output_probability=float(forbidden),wrong_trainval_examples_only=outputs)


def gradients(net,rows,labelmap):
    rows=rows[:192]
    x,y,mask,lengths,bits=trainer.prior.pack(rows,torch.device('cpu'))
    logits,aux=net(x,lengths,bits,True)
    weighted=mask*torch.where(y==trainer.base.EOS,1.5,1.)
    ce=F.cross_entropy(logits.flatten(0,1),y.flatten(),reduction='none').reshape_as(mask)
    language=(ce*weighted).sum()/weighted.sum()
    labels=torch.tensor([labelmap[row[2]] for row in rows])
    auxiliary=.05*F.cross_entropy(aux,labels)
    parameters=list(net.named_parameters());values=[p for _,p in parameters]
    lang=torch.autograd.grad(language,values,retain_graph=True,allow_unused=True)
    extra=torch.autograd.grad(auxiliary,values,allow_unused=True)
    def summarize(gs):return {name:float(g.norm()) if g is not None else 0. for (name,_),g in zip(parameters,gs)}
    return dict(examples=len(rows),weighted_language_loss=float(language),weighted_auxiliary_loss=float(auxiliary),language_gradient_norms=summarize(lang),auxiliary_gradient_norms=summarize(extra))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    assert int(Path('/sys/fs/cgroup/memory.max').read_text())==17179869184
    assert int(Path('/sys/fs/cgroup/memory.swap.max').read_text())==0
    torch.set_num_threads(1);torch.manual_seed(3071)
    baseline=ROOT/'model/weights.json'
    corpus=args.run/'student-2047/corpus.tsv'
    teacher=args.run.parent/'teacher-run-001/teacher-data-reviewed/teacher-train.tsv'
    inputs=[TRAINER,ROOT/'finetune_context_torch.py',ROOT/'train_model_torch.py',baseline,corpus,teacher,
            args.run/'student-2047/latest.pt',args.run/'student-2048/latest.pt',Path(__file__).resolve()]
    before={str(p.resolve()):sha(p) for p in inputs}
    rows=rows_only(corpus,{'train','validation'})
    teacher_rows=rows_only(teacher,{'train'});assert len(teacher_rows)==83
    teacher_set=set(teacher_rows)
    splits={s:[r for r in rows if r[0]==s and r not in teacher_set] for s in ('train','validation')}
    assert [len(splits[k]) for k in splits]==[1583,199]
    labelmap={reply:i for i,reply in enumerate(sorted({r[2] for r in splits['train']+teacher_rows}))}
    initial=json.loads(baseline.read_text());checkpoints={seed:torch.load(args.run/f'student-{seed}/latest.pt',map_location='cpu',weights_only=False) for seed in (2047,2048)}
    assert all(len(labelmap)==c['state']['auxiliary.weight'].shape[0] for c in checkpoints.values())
    results=[];started=time.monotonic()
    for name,seed,latest in (('accepted',2047,False),('latest-2047',2047,True),('latest-2048',2048,True)):
        bits,fraction=(5,4) if seed==2047 else (6,5)
        promoted=trainer.promoted_initial(initial,bits,fraction)
        net=trainer.Network(promoted,len(labelmap),bits,fraction)
        net.load_state_dict(checkpoints[seed]['state'] if latest else checkpoints[seed]['best']['state'])
        assert latest or checkpoints[seed]['best']['active']==0
        profile=dict(name=name,bits=bits,fraction=fraction,splits={s:diagnose(net,splits[s]) for s in splits},gradient_probe=gradients(net,splits['train'],labelmap))
        profile['integer_tensor_changes_vs_initial']={key:sum(a!=b for a,b in zip(torch.tensor(net.exported()[key]).flatten().tolist(),torch.tensor(promoted[key]).flatten().tolist())) for key in trainer.NAMES}
        results.append(profile)
        print(json.dumps(dict(event='profile_complete',name=name,validation=profile['splits']['validation'])),flush=True)
    assert all(sha(Path(p))==digest for p,digest in before.items())
    report=dict(passed=True,scope='Read-only frozen accepted/latest snapshots on1583TRAIN/199validation only; no heldout evaluation or optimizer/GPU work',
        train_examples=1583,validation_examples=199,teacher_train_used_for_aux_label_map_only=83,heldout_metrics_evaluated=False,
        profiles=results,sources_sha256=before,seconds=round(time.monotonic()-started,3),memory_max=17179869184,memory_swap_max=0)
    assert not args.output.exists();args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True,output=str(args.output),sha256=sha(args.output),seconds=report['seconds'])))


if __name__=='__main__':main()
