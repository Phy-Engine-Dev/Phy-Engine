#!/usr/bin/env python3
"""Teacher-free, sequence-focused H16 Q5 warm-start; SSH 16 GiB only."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import signal
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'hardwired'))
sys.path.insert(0, str(ROOT / 'hardwired/conditional_round'))
sys.path.insert(0, str(ROOT / 'hardwired/distillation'))
import torch
import torch.nn.functional as F
import finetune_context_torch as prior
import train_conditional_warmstart as warm
from model_contract import validate_model
from resource_guard_sequence import training_memory_receipt, record_worker, acquire_gpu_lock
NAMES = warm.NAMES
CANONICAL = warm.CANONICAL
ACCEPTED_SHA = warm.ACCEPTED_SHA
assert warm.base.SEP == 27 and warm.base.EOS == 28 and warm.base.BOS == 29

def legal_logits(logits):
    # Alphabet tokens 0..26 plus EOS28; SEP27 and BOS29 never emit.
    return torch.cat((logits[..., :27], logits[..., 28:29]), dim=-1)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def dependency_sources():
    # Bind the files actually imported, including their resolved locations;
    # a new proof of changed dependencies cannot authorize an old checkpoint.
    names = ('resource_guard_sequence', 'train_conditional_warmstart',
             'resource_guard_conditional', 'resource_guard', 'model_contract',
             'train_model_torch', 'finetune_context_torch')
    paths = [Path(sys.modules[name].__file__).resolve() for name in names]
    return {str(path): digest(path) for path in paths}

def atomic_save(value, path):
    temp = path.with_suffix(path.suffix + '.tmp'); torch.save(value, temp); temp.replace(path)

def promoted_initial(initial):
    return warm.promoted_initial(initial, 6, 5)

class Network(warm.Network):
    def __init__(self, initial, profile='output_only'):
        if profile not in ('output_only', 'trust_region'): raise ValueError(profile)
        super().__init__(initial, 1, 6, 5)
        del self.auxiliary
        self.profile = profile
        for name in NAMES:
            parameter = getattr(self, name)
            parameter.requires_grad_(profile == 'trust_region' or name in ('wo', 'bo'))
            self.register_buffer('initial_' + name, parameter.detach().clone())

    def activate(self, state, qat):
        clipped = state.clamp(-1., 63./64.)
        actual = torch.floor(clipped*64+.5)/64 if qat else clipped
        surrogate = state if self.profile == 'trust_region' else clipped
        # Write the actual value directly; subtracting two identical finite
        # surrogates is exactly zero even far beyond the saturation range.
        return actual.detach() + (surrogate - surrogate.detach())

    def hidden_features(self, inputs, lengths, position_bits, qat=True, weights=None):
        weights = self.effective(qat) if weights is None else weights
        context = self.encode(inputs, lengths, weights, qat)
        return self.activate((context @ weights[6])[None] + weights[0][inputs] + weights[2] + position_bits @ weights[5], qat)

    def output_logits(self, hidden, qat=True):
        wo = warm.base.quantize(self.wo, 32, -32, 31) if qat else self.wo
        bo = warm.base.quantize(self.bo, 32, -32, 31) if qat else self.bo
        return hidden @ wo + bo

    def forward(self, inputs, lengths, position_bits, qat=True):
        weights = self.effective(qat)
        hidden = self.hidden_features(inputs, lengths, position_bits, qat, weights)
        return hidden @ weights[3] + weights[4], None

    @torch.no_grad()
    def project(self):
        for name in NAMES:
            parameter = getattr(self, name)
            if self.profile == 'trust_region':
                initial = getattr(self, 'initial_' + name)
                lower = (initial - 1./32).clamp(-1., 31./32)
                upper = (initial + 1./32).clamp(-1., 31./32)
                parameter.copy_(torch.maximum(lower, torch.minimum(upper, parameter)))
            else:
                parameter.clamp_(-1., 31./32)

    def anchor_loss(self):
        return torch.stack([((getattr(self, name)-getattr(self, 'initial_'+name))*32).square().mean() for name in NAMES]).mean()

@torch.no_grad()
def first_error_cache(logits, targets, mask, lengths):
    # Before the first legal teacher-forced error, greedy and target prefixes
    # are identical. Thus this is also the natural greedy first error, including
    # premature EOS and failure to emit target EOS; no rollout or SS is needed.
    predicted = legal_logits(logits).argmax(-1)
    predicted = torch.where(predicted == 27, warm.base.EOS, predicted)
    wrong = (predicted != targets) & mask.bool()
    has_error = wrong.any(0)
    first = wrong.long().argmax(0)
    return torch.where(has_error, first, lengths+1), has_error

def sequence_objective(logits, targets, mask, indices, has_error, reference_probabilities, baseline_correct, profile):
    losses = F.cross_entropy(logits.flatten(0,1), targets.flatten(), reduction='none').reshape_as(mask)
    counts = mask.sum(0).clamp_min(1)
    ce = ((losses*mask).sum(0)/counts).mean()
    columns = torch.arange(logits.shape[1], device=logits.device)
    scores = legal_logits(logits)[indices, columns]
    desired = targets[indices, columns]
    desired = torch.where(desired == warm.base.EOS, 27, desired)
    target_scores = scores.gather(1, desired[:, None]).squeeze(1)
    other = scores.scatter(1, desired[:, None], float('-inf')).max(-1).values
    error_hinge = (F.relu(.1 + other - target_scores)*has_error).sum()/has_error.sum().clamp_min(1)
    if profile == 'output_only':
        kl = F.kl_div(F.log_softmax(legal_logits(logits), -1), reference_probabilities, reduction='none').sum(-1)
        keep = (((kl*mask).sum(0)/counts)*baseline_correct).sum()/baseline_correct.sum().clamp_min(1)
    else:
        keep = ce.new_zeros(())
    return ce, error_hinge, keep

def safe_clip_gradients(parameters):
    gradients = [p.grad for p in parameters if p.grad is not None]
    # Float64 norm avoids squared float32 overflow for long identity-STE BPTT.
    norm = torch.linalg.vector_norm(torch.stack([torch.linalg.vector_norm(g.double()) for g in gradients]))
    if not bool(torch.isfinite(norm)): return False, float(norm)
    multiplier = (1./(norm+1.e-6)).clamp_max(1.).float()
    for gradient in gradients: gradient.mul_(multiplier)
    return True, float(norm)

def load_data():
    original = [tuple(line.split('\t')) for line in (ROOT/'model/corpus.tsv').read_text().splitlines() if line and not line.startswith('#')]
    corpus = warm.base.make_corpus(original)
    splits = {name:[row for row in corpus if row[0]==name] for name in ('train','validation','test','legacy_holdout')}
    assert [len(v) for v in splits.values()]==[1583,199,234,5]
    assert all(len(reply)<64 for _,_,reply in splits['train'])
    return corpus, splits

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--initial',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--teacher-data',type=Path,help='Metadata only; no teacher row is used for optimization.')
    parser.add_argument('--seed',type=int,choices=(2049,2050),required=True);parser.add_argument('--device',type=int,required=True)
    parser.add_argument('--seconds',type=float,default=1800.);parser.add_argument('--resume',type=Path)
    parser.add_argument('--worker-pid-file',type=Path)
    args=parser.parse_args();memory_start=training_memory_receipt();record_worker(args.worker_pid_file)
    assert args.seconds==1800. and digest(args.initial)==ACCEPTED_SHA
    args.output.mkdir(parents=True,exist_ok=False)
    profile='output_only' if args.seed==2049 else 'trust_region'
    recipe=dict(seed=args.seed,profile=profile,bits=6,fraction=5,hidden=16,teacher_weight=0.,auxiliary_weight=0.,scheduled_sampling=0.,canonical_repeat=100,canonical_prompts=list(CANONICAL),eos_weight=1.,sequence_equal_ce=True,first_error_hinge_weight=.2,first_error_margin=.1,error_cache_refresh_actual_seconds=60.,kl_correct_initial_train_weight=.05 if profile=='output_only' else 0.,weight_anchor=.001 if profile=='trust_region' else 0.,integer_trust_region=1 if profile=='trust_region' else None,integer_quantum=1./32,learning_rates=[.0001,.00005,.00002],learning_rate_boundaries=[1080.,1530.],gradient_norm_clip=1.,activation_backward='identity' if profile=='trust_region' else 'true_hardclip')
    torch.set_num_threads(1);torch.manual_seed(args.seed);torch.cuda.manual_seed_all(args.seed);torch.backends.cuda.matmul.allow_tf32=False
    device=torch.device('cuda',args.device);properties=torch.cuda.get_device_properties(device);assert 'V100' in properties.name
    gpu_lock=acquire_gpu_lock(str(properties.uuid));accepted=json.loads(args.initial.read_text());initial=promoted_initial(accepted)
    corpus,splits=load_data();canonical=[row for row in splits['train'] if row[1] in CANONICAL]
    training=splits['train']+canonical*99;assert len(canonical)==5 and len(training)==2078
    x,y,mask,lengths,bits=prior.pack(training,device)
    network=Network(initial,profile).to(device);assert all(network.exported()[name]==initial[name] for name in NAMES)
    parameters=[p for p in network.parameters() if p.requires_grad]
    optimizer=torch.optim.AdamW(parameters,lr=.0001,weight_decay=0.)
    with torch.no_grad():
        initial_features=network.hidden_features(x,lengths,bits,True)
        baseline_logits=network.output_logits(initial_features,True)
        initial_first,initial_errors=first_error_cache(baseline_logits,y,mask,lengths)
        baseline_correct=~initial_errors;reference_probabilities=legal_logits(baseline_logits).softmax(-1).detach()
        fixed_features=initial_features if profile=='output_only' else None
    hashes=dict(initial_sha256=digest(args.initial),original_splits_sha256=warm.split_hash(corpus),source_sha256=digest(Path(__file__)),dependency_sources_sha256=dependency_sources(),torch_version=str(torch.__version__),cuda_version=torch.version.cuda)
    resumed=torch.load(args.resume,map_location='cpu',weights_only=False) if args.resume else None
    if resumed:
        assert resumed['recipe']==recipe and resumed['hashes']==hashes and resumed['requested_seconds']==args.seconds
        network.load_state_dict(resumed['state']);optimizer.load_state_dict(resumed['optimizer'])
        for state in optimizer.state.values():
            for key,value in state.items():
                if isinstance(value,torch.Tensor) and key!='step':state[key]=value.to(device)
        torch.set_rng_state(resumed['cpu_rng']);torch.cuda.set_rng_state(resumed['cuda_rng'],device)
    active=resumed['active'] if resumed else 0.;step=resumed['step'] if resumed else 0;prior_active=active
    canon=prior.evaluate(network,canonical,device);validation=prior.evaluate(network,splits['validation'],device)
    if not resumed:assert canon['exact_complete_replies']==5 and validation['exact_complete_replies']==25
    rank=lambda c,v:(int(c['exact_complete_replies']==5),c['exact_complete_replies'],v['exact_complete_replies'],-v['negative_log_likelihood'])
    best=resumed['best'] if resumed else dict(state={k:v.detach().cpu().clone() for k,v in network.state_dict().items()},canonical=canon,validation=validation,active=0.,step=0)
    best_key=rank(best['canonical'],best['validation']);atomic_save(best,args.output/'best.pt')
    for name,value in [('initial-weights.json',initial),('candidate-weights.json',network.exported())]:(args.output/name).write_text(json.dumps(value,indent=2)+'\n')
    start_utc=dt.datetime.now(dt.timezone.utc).isoformat();started=time.monotonic()
    ledger=dict(start_utc=start_utc,requested_actual_training_seconds=args.seconds,seed=args.seed,recipe=recipe,hashes=hashes,confirmed_prior_optimizer_seconds=prior_active,gpu_uuid=str(properties.uuid),gpu=properties.name,torch_version=torch.__version__,cuda_version=torch.version.cuda,memory_cgroup_start=memory_start,per_gpu_process_lock=gpu_lock.name,teacher_runtime_dependency=False,teacher_training_rows=0,initial_canonical=canon,initial_validation=validation,baseline_naturally_correct_original_train=int(baseline_correct[:1583].sum()),trainable_parameters=sum(p.numel() for p in parameters),frozen_hidden_feature_cache=profile=='output_only',frozen_hidden_feature_cache_bytes=fixed_features.numel()*fixed_features.element_size() if fixed_features is not None else 0)
    (args.output/'started.json').write_text(json.dumps(ledger,indent=2)+'\n');print(json.dumps({k:v for k,v in ledger.items() if k not in ('initial_canonical','initial_validation')}),flush=True)
    stopped=False;failure=None;history=[];evaluation_seconds=0.;cache_seconds=resumed['cache_seconds'] if resumed else 0.;next_eval=time.monotonic()+30.;next_cache=resumed['next_cache'] if resumed else active
    first=resumed['first'].to(device) if resumed else initial_first
    has_error=resumed['has_error'].to(device) if resumed else initial_errors
    def request_stop(_signum,_frame):
        nonlocal stopped
        stopped=True
    signal.signal(signal.SIGTERM,request_stop);signal.signal(signal.SIGINT,request_stop)
    def save_latest():
        atomic_save(dict(state=network.state_dict(),optimizer=optimizer.state_dict(),active=active,step=step,best=best,recipe=recipe,hashes=hashes,requested_seconds=args.seconds,cpu_rng=torch.get_rng_state(),cuda_rng=torch.cuda.get_rng_state(device),first=first.detach().cpu(),has_error=has_error.detach().cpu(),next_cache=next_cache,cache_seconds=cache_seconds),args.output/'latest.pt')
    torch.cuda.synchronize(device)
    while active<args.seconds and not stopped:
        if active>=next_cache:
            stamp=time.monotonic()
            with torch.no_grad():
                cached=network.output_logits(fixed_features,True) if fixed_features is not None else network(x,lengths,bits,True)[0]
                first,has_error=first_error_cache(cached,y,mask,lengths)
            torch.cuda.synchronize(device);cache_seconds+=time.monotonic()-stamp;next_cache=active+60.
        tick=time.monotonic();ids=torch.randint(len(training),(192,),device=device)
        logits=network.output_logits(fixed_features[:,ids],True) if fixed_features is not None else network(x[:,ids],lengths[ids],bits[:,ids],True)[0]
        ce,hinge,keep=sequence_objective(logits,y[:,ids],mask[:,ids],first[ids],has_error[ids],reference_probabilities[:,ids],baseline_correct[ids],profile)
        anchor=network.anchor_loss() if profile=='trust_region' else ce.new_zeros(())
        loss=ce+.2*hinge+(.05*keep if profile=='output_only' else .001*anchor)
        optimizer.zero_grad(set_to_none=True);loss.backward();finite,norm=safe_clip_gradients(parameters)
        if not finite or not bool(torch.isfinite(loss)):
            torch.cuda.synchronize(device);active+=time.monotonic()-tick;failure='nonfinite loss or full-encoder gradient';break
        for group in optimizer.param_groups:group['lr']=.0001 if active<1080. else .00005 if active<1530. else .00002
        optimizer.step();network.project();torch.cuda.synchronize(device);active+=time.monotonic()-tick;step+=1
        if time.monotonic()>=next_eval or active>=args.seconds:
            stamp=time.monotonic();canon=prior.evaluate(network,canonical,device);validation=prior.evaluate(network,splits['validation'],device)
            exported=network.exported();changes={name:sum(a!=b for a,b in zip(torch.tensor(exported[name]).flatten().tolist(),torch.tensor(initial[name]).flatten().tolist())) for name in NAMES}
            entry=dict(step=step,actual_optimizer_seconds=active,loss=float(loss),sequence_ce=float(ce),first_error_hinge=float(hinge),preservation_kl=float(keep),weight_anchor=float(anchor),gradient_norm_before_clip=norm,canonical_exact=canon['exact_complete_replies'],canonical_outputs=canon['outputs'],validation={k:v for k,v in validation.items() if k!='outputs'},integer_coefficient_changes=changes)
            history.append(entry);print(json.dumps(entry),flush=True)
            key=rank(canon,validation)
            if key>best_key:
                best_key=key;best=dict(state={k:v.detach().cpu().clone() for k,v in network.state_dict().items()},canonical=canon,validation=validation,active=active,step=step)
                atomic_save(best,args.output/'best.pt');(args.output/'candidate-weights.json').write_text(json.dumps(exported,indent=2)+'\n')
            save_latest();evaluation_seconds+=time.monotonic()-stamp;next_eval=time.monotonic()+30.
    end_utc=dt.datetime.now(dt.timezone.utc).isoformat();save_latest();network.load_state_dict(best['state']);exported=network.exported()
    (args.output/'weights.json').write_text(json.dumps(exported,indent=2)+'\n')
    result=dict(passed=not stopped and failure is None and active>=args.seconds,**ledger,actual_optimizer_seconds=active,current_phase_optimizer_seconds=active-prior_active,optimizer_steps=step,end_training_utc=end_utc,wall_seconds=time.monotonic()-started,evaluation_seconds=evaluation_seconds,train_error_cache_seconds=cache_seconds,selected_checkpoint_optimizer_seconds=best['active'],selected_checkpoint_step=best['step'],weight_bits=6,weight_fraction_bits=5,canonical=prior.evaluate(network,canonical,device),validation=prior.evaluate(network,splits['validation'],device),canonical_product_eligible=best['canonical']['exact_complete_replies']==5,heldout_evaluation_not_started=True,nonfinite_failure=failure,weights_sha256=digest(args.output/'weights.json'),script_sha256=digest(Path(__file__)),memory_cgroup_final=training_memory_receipt(),history=history)
    (args.output/'training-report.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(dict(event='finished',passed=result['passed'],seed=args.seed,actual_optimizer_seconds=active)),flush=True)
    if not result['passed']:sys.exit(1)

if __name__=='__main__':main()
