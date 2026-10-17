#!/usr/bin/env python3
"""Short, measured PyTorch training of an H4 int3/Q2 conditional character NN."""
from __future__ import annotations
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / '0035.chat_llm'
REPO = ROOT.parents[1]
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / 'hardwired/distillation'))
import torch
import torch.nn.functional as F
import train_model_torch as corpus_source
import finetune_context_torch as batching
import resource_guard as shared_guard
from reference import NAMES, DECODER, validate, IntegerModel

CANONICAL = ('hi', 'hello', 'bye', 'thanks', 'how are you')
V100 = {'GPU-d9f81762-6dcc-0537-8ee0-06c789fb7287', 'GPU-7b4e0d3c-dfbd-f789-1cc4-bdf0758ac37c'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def source_hashes(initial=None):
    paths = [Path(__file__).resolve(), ROOT / 'reference.py',
             Path(corpus_source.__file__).resolve(), Path(batching.__file__).resolve(),
             Path(shared_guard.__file__).resolve(), BASE / 'model/corpus.tsv']
    if initial is not None:
        paths.append(initial.resolve())
    return {str(p): digest(p) for p in paths}


class Network(torch.nn.Module):
    def __init__(self, hidden=4, initial=None):
        super().__init__()
        if hidden not in (4, 8):
            raise ValueError(hidden)
        self.hidden = hidden
        shapes = {'wx': (30, hidden), 'wh': (hidden, hidden), 'bh': (hidden,),
                  'wo': (hidden, 30), 'bo': (30,), 'wp': (6, hidden), 'wc': (hidden, hidden)}
        for name, shape in shapes.items():
            value = torch.randn(shape) * (.35 if name in ('wx', 'wo') else .15)
            if name in ('bh', 'bo'):
                value.zero_()
            if name in ('wh', 'wc'):
                value += torch.eye(hidden) * .5
            self.register_parameter(name, torch.nn.Parameter(value.clamp(-1., .75)))
        if initial is not None:
            validate(initial)
            if initial['hidden'] != hidden:
                raise ValueError('initial hidden dimension')
            with torch.no_grad():
                for name in NAMES:
                    getattr(self, name).copy_(torch.tensor(initial[name]) / 4.)

    def effective(self, qat):
        values = tuple(getattr(self, name) for name in NAMES)
        return tuple(corpus_source.quantize(v, 4, -4, 3) for v in values) if qat else values

    @staticmethod
    def activate(state, qat):
        clipped = state.clamp(-1., 63. / 64.)
        rounded = torch.floor(clipped * 64 + .5) / 64 if qat else clipped
        return clipped + (rounded - clipped).detach()

    def encode(self, inputs, prompt_lengths, weights, qat=True):
        state = torch.zeros(inputs.shape[1], self.hidden, device=inputs.device)
        for t in range(int(prompt_lengths.max()) + 2):
            following = self.activate(state @ weights[1] + weights[0][inputs[t]] + weights[2], qat)
            state = torch.where((t <= prompt_lengths + 1)[:, None], following, state)
        return state

    def decode(self, context, previous, position, weights=None, qat=True):
        weights = self.effective(qat) if weights is None else weights
        pos = torch.as_tensor(position, device=context.device, dtype=torch.long)
        bits = ((pos[..., None] >> torch.arange(6, device=context.device)) & 1).float()
        return self.activate(context @ weights[6] + weights[0][previous] + weights[2] + bits @ weights[5], qat)

    def forward(self, inputs, lengths, position_bits, qat=True):
        w = self.effective(qat)
        context = self.encode(inputs, lengths, w, qat)
        state = self.activate((context @ w[6])[None] + w[0][inputs] + w[2] + position_bits @ w[5], qat)
        return state @ w[3] + w[4], None

    @torch.no_grad()
    def project(self):
        for name in NAMES:
            getattr(self, name).clamp_(-1., .75)

    def exported(self):
        result = {name: torch.floor(getattr(self, name).detach().cpu() * 4 + .5).clamp(-4, 3).int().tolist()
                  for name in NAMES}
        result.update(hidden=self.hidden, weight_bits=3, learned_weight_bits=3,
                      effective_weight_bits=3, weight_fraction_bits=2, weight_scale=4,
                      hidden_scale=64, hidden_fraction_bits=6, hidden_bits=7,
                      decoder=DECODER, position_bits=6, independent_context_projection=True,
                      fixed_residual_diagonal=0, model_kind='trained_conditional_character_neural_network')
        validate(result)
        return result


def load_data():
    original = [tuple(line.split('\t')) for line in (BASE / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = corpus_source.make_corpus(original)
    splits = {name: [r for r in corpus if r[0] == name]
              for name in ('train', 'validation', 'test', 'legacy_holdout')}
    assert [len(v) for v in splits.values()] == [1583, 199, 234, 5]
    return corpus, splits


def finite_clip(parameters):
    gradients = [p.grad for p in parameters if p.grad is not None]
    norm = torch.linalg.vector_norm(torch.stack([torch.linalg.vector_norm(g.double()) for g in gradients]))
    if not bool(torch.isfinite(norm)):
        return False, float(norm)
    factor = (1. / (norm + 1.e-6)).clamp_max(1.).float()
    for gradient in gradients:
        gradient.mul_(factor)
    return True, float(norm)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', choices=('prepare', 'train', 'evaluate'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--hidden', type=int, choices=(4, 8), default=4)
    parser.add_argument('--seed', type=int, default=2037)
    parser.add_argument('--device', type=int, default=0)
    parser.add_argument('--seconds', type=float, default=300.)
    parser.add_argument('--weights', type=Path)
    parser.add_argument('--selection', type=Path)
    parser.add_argument('--resume', type=Path)
    parser.add_argument('--worker-pid-file', type=Path)
    args = parser.parse_args()
    memory_begin = shared_guard.training_memory_receipt()
    args.output.mkdir(parents=True, exist_ok=False)
    shared_guard.record_worker(args.worker_pid_file)
    hashes = source_hashes(args.weights)
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    initial = json.loads(args.weights.read_text()) if args.weights else None
    network = Network(args.hidden, initial)
    if args.stage == 'prepare':
        weights = network.exported()
        write_json(args.output / 'weights.json', weights)
        write_json(args.output / 'prepare-report.json', dict(passed=True, seed=args.seed,
            coefficient_count=validate(weights)['coefficient_count'], sources_sha256=hashes,
            weights_sha256=digest(args.output / 'weights.json'), memory_cgroup=memory_begin,
            optimizer_seconds=0))
        return
    _, splits = load_data()
    canonical = [r for r in splits['train'] if r[1] in CANONICAL]
    if args.stage == 'evaluate':
        if not args.weights or not args.selection:
            raise ValueError('weights and frozen TRAIN/validation selection are required')
        selection = json.loads(args.selection.read_text())
        assert selection['choice_frozen_before_heldout'] and selection['weights_sha256'] == digest(args.weights)
        reports = {name: batching.evaluate(network, rows, torch.device('cpu')) for name, rows in splits.items()}
        write_json(args.output / 'evaluation-report.json', dict(passed=True,
            choice_frozen_before_heldout=True, selection_sha256=digest(args.selection),
            weights_sha256=digest(args.weights), teacher_forced_scope='30 logits, including SEP/BOS',
            greedy_scope='28 legal tokens, natural EOS required', quality_scope='tiny corpus demonstration; not a general chat model',
            memory_cgroup_begin=memory_begin, memory_cgroup_final=shared_guard.training_memory_receipt(), reports=reports))
        return
    if not 0 < args.seconds <= 300:
        raise ValueError('this experiment has a bounded 300-second actual optimizer budget')
    pipeline = (REPO / 'results/chat-gpu-training-20261014/.training-pipeline.lock').open('a+')
    fcntl.flock(pipeline, fcntl.LOCK_EX | fcntl.LOCK_NB)
    device = torch.device('cuda', args.device)
    properties = torch.cuda.get_device_properties(device)
    uuid = 'GPU-' + str(properties.uuid).removeprefix('GPU-')
    assert 'V100' in properties.name and uuid in V100
    directory = ROOT / 'run-artifacts-20261014/.gpu-locks'
    directory.mkdir(parents=True, exist_ok=True)
    gpu_lock = (directory / (uuid + '.lock')).open('a+')
    fcntl.flock(gpu_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = False
    network.to(device)
    train = splits['train'] + canonical * 49
    x, y, mask, lengths, bits = batching.pack(train, device)
    parameters = list(network.parameters())
    optimizer = torch.optim.AdamW(parameters, lr=.003, weight_decay=0.)
    rank = lambda c, v: (c['exact_complete_replies'], v['exact_complete_replies'], -v['negative_log_likelihood'])
    canon = batching.evaluate(network, canonical, device)
    val = batching.evaluate(network, splits['validation'], device)
    best = dict(state={k: v.detach().cpu().clone() for k, v in network.state_dict().items()}, active=0., step=0, canonical=canon, validation=val)
    active, step, history, eval_seconds = 0., 0, [], 0.
    if args.resume:
        resumed = torch.load(args.resume, map_location='cpu', weights_only=False)
        assert resumed['sources_sha256'] == hashes and resumed['seed'] == args.seed and resumed['seconds'] == args.seconds
        assert resumed['torch'] == torch.__version__ and resumed['cuda'] == torch.version.cuda
        network.load_state_dict(resumed['state']); optimizer.load_state_dict(resumed['optimizer'])
        for state in optimizer.state.values():
            for key, value in state.items():
                if isinstance(value, torch.Tensor) and key != 'step':
                    state[key] = value.to(device)
        active, step, best, history = resumed['active'], resumed['step'], resumed['best'], resumed['history']
        torch.set_rng_state(resumed['cpu_rng']); torch.cuda.set_rng_state(resumed['cuda_rng'], device)
    key = rank(best['canonical'], best['validation'])
    write_json(args.output / 'initial-weights.json', network.exported())
    prior = active; started = time.monotonic(); start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    ledger = dict(seed=args.seed, hidden=args.hidden, coefficient_count=validate(network.exported())['coefficient_count'],
        requested_actual_optimizer_seconds=args.seconds, confirmed_prior_optimizer_seconds=prior,
        gpu_uuid=uuid, gpu=properties.name, torch=torch.__version__, cuda=torch.version.cuda,
        start_utc=start_utc, sources_sha256=hashes, memory_cgroup_begin=memory_begin,
        training_rows=len(train), original_training_rows=1583, canonical_repeat=50,
        teacher_training_rows=0, auxiliary_head=False, runtime_response_table=False)
    write_json(args.output / 'started.json', ledger); print(json.dumps(ledger), flush=True)
    stopped = False
    def stop(_sig, _frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    def save():
        torch.save(dict(state=network.state_dict(), optimizer=optimizer.state_dict(), active=active, step=step,
            best=best, history=history, sources_sha256=hashes, seed=args.seed, seconds=args.seconds,
            torch=torch.__version__, cuda=torch.version.cuda, cpu_rng=torch.get_rng_state(),
            cuda_rng=torch.cuda.get_rng_state(device)), args.output / 'latest.pt')
    next_eval = time.monotonic() + 20.; failure = None
    torch.cuda.synchronize(device)
    while active < args.seconds and not stopped:
        tick = time.monotonic(); qat = active >= min(45., args.seconds / 5.)
        ids = torch.randint(len(train), (192,), device=device)
        logits, _ = network(x[:, ids], lengths[ids], bits[:, ids], qat)
        losses = F.cross_entropy(logits.flatten(0, 1), y[:, ids].flatten(), reduction='none').reshape_as(mask[:, ids])
        loss = ((losses * mask[:, ids]).sum(0) / mask[:, ids].sum(0)).mean()
        optimizer.zero_grad(set_to_none=True); loss.backward(); finite, norm = finite_clip(parameters)
        if not finite or not bool(torch.isfinite(loss)):
            failure = 'nonfinite loss or gradient'; torch.cuda.synchronize(device); active += time.monotonic() - tick; break
        for group in optimizer.param_groups:
            group['lr'] = .003 if active < 180. else .001 if active < 255. else .0003
        optimizer.step(); network.project(); torch.cuda.synchronize(device)
        active += time.monotonic() - tick; step += 1
        if time.monotonic() >= next_eval or active >= args.seconds:
            stamp = time.monotonic()
            canon = batching.evaluate(network, canonical, device); val = batching.evaluate(network, splits['validation'], device)
            entry = dict(step=step, actual_optimizer_seconds=active, qat=qat, loss=float(loss), gradient_norm=norm,
                canonical_exact=canon['exact_complete_replies'], canonical_outputs=canon['outputs'],
                validation={k: v for k, v in val.items() if k != 'outputs'})
            history.append(entry); print(json.dumps(entry), flush=True)
            if rank(canon, val) > key:
                key = rank(canon, val); best = dict(state={k: v.detach().cpu().clone() for k, v in network.state_dict().items()}, active=active, step=step, canonical=canon, validation=val)
            save(); eval_seconds += time.monotonic() - stamp; next_eval = time.monotonic() + 20.
    save(); network.load_state_dict(best['state'])
    write_json(args.output / 'weights.json', network.exported())
    frozen = dict(choice_frozen_before_heldout=True, frozen_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
        weights_sha256=digest(args.output / 'weights.json'), selected_checkpoint_optimizer_seconds=best['active'],
        canonical_complete=best['canonical']['exact_complete_replies'], validation_complete=best['validation']['exact_complete_replies'],
        validation_negative_log_likelihood=best['validation']['negative_log_likelihood'],
        selection_rule='Canonical TRAIN complete replies, then fixed 199 validation complete replies, then validation NLL. No heldout input selects a checkpoint.')
    write_json(args.output / 'validation-selection.json', frozen)
    assert source_hashes(args.weights) == hashes
    result = dict(passed=failure is None and not stopped and active >= args.seconds, **ledger,
        end_utc=dt.datetime.now(dt.timezone.utc).isoformat(), actual_optimizer_seconds=active,
        current_phase_optimizer_seconds=active-prior, optimizer_steps=step, wall_seconds=time.monotonic()-started,
        evaluation_seconds=eval_seconds, history=history, selected=frozen,
        canonical=best['canonical'], validation=best['validation'], nonfinite_failure=failure,
        memory_cgroup_final=shared_guard.training_memory_receipt(), sources_unchanged=True,
        heldout_evaluation_not_started=True, general_chat_model=False)
    write_json(args.output / 'training-report.json', result)
    print(json.dumps(dict(event='finished', passed=result['passed'], actual_optimizer_seconds=active)), flush=True)
    if not result['passed']:
        sys.exit(1)


if __name__ == '__main__':
    main()
