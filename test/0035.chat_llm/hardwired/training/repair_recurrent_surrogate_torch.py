#!/usr/bin/env python3
"""Bounded objective repair using a smooth surrogate for saturated activations.

Integer forward values and Wh/Wo fan-in 4/8 are unchanged. The softsign
surrogate supplies a nonzero derivative outside the clipped hidden range.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import math
import signal
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import train_model_torch as base
import torch
import torch.nn.functional as F

CANONICAL = ('hi', 'hello', 'bye', 'thanks', 'how are you')
NAMES = ('wx', 'wh', 'bh', 'wo', 'bo')

class Network(base.Network):
    def __init__(self, initial, classes):
        super().__init__(16, 5, 4)
        scale = initial['weight_scale']
        with torch.no_grad():
            for name in NAMES:
                getattr(self, name).copy_(torch.tensor(initial[name]) / scale)
        self.auxiliary = torch.nn.Linear(16, classes)
        self.pruning = 1.
        for name, fan_in in (('wh', 4), ('wo', 8)):
            mask = torch.zeros_like(getattr(self, name))
            indices = torch.argsort(getattr(self, name).detach().abs(), dim=0,
                                    descending=True, stable=True)[:fan_in]
            mask.scatter_(0, indices, 1.)
            self.register_buffer(name + '_mask', mask)

    def step(self, hidden, token, weights, qat):
        wx, wh, bh, _, _ = weights
        preactivation = hidden @ wh + wx[token] + bh
        actual = preactivation.clamp(-1., 63. / 64.)
        if qat:
            actual = torch.floor(actual * 64 + .5) / 64
        surrogate = preactivation / (1. + preactivation.abs())
        return actual.detach() + (surrogate - surrogate.detach())

    def effective(self, qat):
        result = []
        for name in NAMES:
            value = getattr(self, name)
            if name in ('wh', 'wo'):
                value = value * (1. - self.pruning * (1. - getattr(self, name + '_mask')))
            result.append(base.quantize(value, 16, -16, 15) if qat else value)
        return tuple(result)

    def exported(self):
        result = {name: torch.floor(value.detach().cpu() * 16 + .5)
                  .clamp(-16, 15).int().tolist()
                  for name, value in zip(NAMES, self.effective(True))}
        result.update(hidden=16, weight_bits=5, weight_fraction_bits=4,
                      weight_scale=16, hidden_scale=64,
                      decoder='plain_recurrent_character_language_model',
                      structured_sparse_fan_in={'wh': 4, 'wo': 8})
        return result

    def forward_training(self, inputs, lengths, sampling):
        weights = self.effective(True)
        hidden = torch.zeros(inputs.shape[1], 16, device=inputs.device)
        context = hidden.clone(); logits = []; previous = inputs[0]
        for t, teacher_token in enumerate(inputs):
            token = teacher_token
            if sampling and t:
                replace = ((t > lengths + 1)
                           & (torch.rand(inputs.shape[1], device=inputs.device) < sampling))
                token = torch.where(replace, previous, token)
            hidden = self.step(hidden, token, weights, True)
            context = torch.where((t == lengths + 1)[:, None], hidden, context)
            scores = hidden @ weights[3] + weights[4]
            logits.append(scores)
            if sampling:
                permitted = scores.detach().clone()
                permitted[:, base.SEP] = float('-inf')
                permitted[:, base.BOS] = float('-inf')
                previous = permitted.argmax(-1)
        return torch.stack(logits), self.auxiliary(context)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--initial', type=Path, required=True)
    parser.add_argument('--phase-log', type=Path, required=True)
    parser.add_argument('--previous-report', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--device', type=int, default=1)
    parser.add_argument('--total-seconds', type=float, default=1800.)
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    prior_entries = []
    for line in args.phase_log.read_text().splitlines():
        try:
            entry = json.loads(line)
            if 'actual_optimizer_seconds' in entry: prior_entries.append(entry)
        except json.JSONDecodeError:
            pass
    assert prior_entries
    previous_report = json.loads(args.previous_report.read_text())
    confirmed_prior = previous_report['actual_optimizer_seconds']
    requested = args.total_seconds - confirmed_prior
    assert requested > 0
    torch.set_num_threads(1); torch.manual_seed(2043); torch.cuda.manual_seed_all(2043)
    torch.backends.cuda.matmul.allow_tf32 = False
    device = torch.device('cuda', args.device)
    properties = torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name
    initial = json.loads(args.initial.read_text())
    assert initial['hidden'] == 16 and 'wc' not in initial and 'wp' not in initial
    original = [line.split('\t') for line in
                (Path(__file__).resolve().parents[2] / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name] for name in
              ('train', 'validation', 'test', 'legacy_holdout')}
    assert [len(rows) for rows in splits.values()] == [1583, 199, 234, 5]
    canonical = [row for row in splits['train'] if row[1] in CANONICAL]
    boost = set(CANONICAL) | {'who are you', 'what is your name', 'please help',
                              'can you chat', 'one plus one', 'thank you', 'hey'}
    training = splits['train'] + [row for row in splits['train'] if row[1] in boost] * 79
    labels = {reply: i for i, reply in enumerate(sorted({row[2] for row in training}))}
    targets = torch.tensor([labels[row[2]] for row in training], device=device)
    x, y, mask = base.pack(training, device)
    lengths = torch.tensor([len(row[1]) for row in training], device=device)
    network = Network(initial, len(labels)).to(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=.0015, weight_decay=1.e-5)
    (args.output / 'corpus.tsv').write_text('\n'.join('\t'.join(row) for row in corpus) + '\n')
    (args.output / 'initial-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    network.pruning = 1.
    (args.output / 'initial-sparse-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    network.pruning = 1.
    torch.cuda.synchronize(device)
    start = time.monotonic(); start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    ledger = dict(start_utc=start_utc, requested_phase_optimizer_seconds=requested,
                  requested_actual_training_seconds=args.total_seconds,
                  prior_sparse_conditional_confirmed_optimizer_seconds=previous_report['prior_sparse_conditional_confirmed_optimizer_seconds'],
                  prior_recurrent_actual_optimizer_seconds=previous_report['current_model_optimizer_seconds'],
                  prior_unrecorded_tail='Excluded: stopped between 30-second diagnostic records; verified total is a conservative lower bound.',
                  prior_log_sha256=hashlib.sha256(args.phase_log.read_bytes()).hexdigest(),
                  source_weights_sha256=hashlib.sha256(args.initial.read_bytes()).hexdigest(),
                  source_initialization='Continue the sparsity-valid checkpoint of the bounded recurrent repair; preserve integer5Q4 matrices and topology',
                  gpu=properties.name, gpu_uuid=str(properties.uuid),
                  torch_version=torch.__version__, cuda_version=torch.version.cuda,
                  seed=2043, sparse_fan_in={'wh': 4, 'wo': 8}, canonical_repeat=80,
                  prune_actual_seconds=0.,
                  activation_training_derivative='Softsign surrogate; integer clipped Q6 forward unchanged',
                  recurrent_decoder=True, auxiliary_training_only_head=True)
    (args.output / 'started.json').write_text(json.dumps(ledger, indent=2) + '\n')
    print(json.dumps(dict(event='started', **ledger)), flush=True)
    stop_requested = False
    def request_stop(_signum, _frame):
        nonlocal stop_requested
        stop_requested = True
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    active = 0.; step = 0; history = []; evaluation_seconds = 0.
    next_eval = time.monotonic() + 30.; best = None; best_key = (-1, -1, -float('inf'))
    best_active = 0.; best_step = 0
    while active < requested and not stop_requested:
        tick = time.monotonic()
        network.pruning = 1.
        progress = active / requested
        # A mix of teacher batches and genuine autoregressive predecessor
        # replacement trains recovery without discarding the sequence target.
        sampling = 0. if step % 4 == 0 else .2
        ids = torch.randint(len(training), (128,), device=device)
        logits, aux = network.forward_training(x[:, ids], lengths[ids], sampling)
        selected_mask = mask[:, ids]
        losses = F.cross_entropy(logits.flatten(0, 1), y[:, ids].flatten(),
                                 reduction='none').reshape_as(selected_mask)
        loss = (losses * selected_mask).sum() / selected_mask.sum()
        loss += .15 * F.cross_entropy(aux, targets[ids])
        optimizer.zero_grad(set_to_none=True); loss.backward()
        torch.nn.utils.clip_grad_norm_(network.parameters(), 1.)
        for group in optimizer.param_groups:
            group['lr'] = .0007 if progress < .65 else .0003
        optimizer.step()
        with torch.no_grad():
            for name in NAMES:
                getattr(network, name).clamp_(-1., 15. / 16.)
                if name in ('wh', 'wo') and network.pruning == 1.:
                    getattr(network, name).mul_(getattr(network, name + '_mask'))
        torch.cuda.synchronize(device); active += time.monotonic() - tick; step += 1
        if time.monotonic() >= next_eval:
            evaluation_start = time.monotonic()
            validation = base.evaluate(network, splits['validation'], device)
            canon = base.evaluate(network, canonical, device)
            entry = dict(step=step, actual_optimizer_seconds=active,
                         cumulative_confirmed_optimizer_seconds=confirmed_prior + active,
                         pruning=network.pruning, sampling=sampling, loss=float(loss),
                         canonical_exact=canon['exact_complete_replies'],
                         canonical_outputs=canon['outputs'],
                         validation={key: value for key, value in validation.items() if key != 'outputs'})
            history.append(entry); print(json.dumps(entry), flush=True)
            key = (canon['exact_complete_replies'], validation['exact_complete_replies'],
                   -validation['negative_log_likelihood'])
            if network.pruning == 1. and key > best_key:
                best_key = key
                best = {name: value.detach().cpu().clone() for name, value in network.state_dict().items()}
                best_active, best_step = active, step
                torch.save(dict(state=best, active_optimizer_seconds=active, step=step,
                                validation=validation, canonical=canon), args.output / 'best.pt')
                (args.output / 'candidate-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
            evaluation_seconds += time.monotonic() - evaluation_start
            next_eval = time.monotonic() + 30.
    end_training_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    if best is None:
        best = {name: value.detach().cpu().clone() for name, value in network.state_dict().items()}
        best_active, best_step = active, step
    network.load_state_dict(best); network.pruning = 1.
    weights = network.exported()
    assert max(sum(row[col] != 0 for row in weights['wh']) for col in range(16)) <= 4
    assert max(sum(row[col] != 0 for row in weights['wo']) for col in range(30)) <= 8
    (args.output / 'weights.json').write_text(json.dumps(weights, indent=2) + '\n')
    result = dict(passed=not stop_requested and active >= requested,
                  framework='PyTorch', torch_version=torch.__version__,
                  cuda_version=torch.version.cuda, gpu=properties.name,
                  gpu_uuid=str(properties.uuid), hidden=16, weight_bits=5,
                  weight_fraction_bits=4, seed=2043,
                  architecture='Sparse quantized plain Elman recurrent character language model; Wh fan-in4, Wo fan-in8; no fixed context or positional matrix',
                  requested_actual_training_seconds=args.total_seconds,
                  actual_optimizer_seconds=confirmed_prior + active,
                  current_model_optimizer_seconds=previous_report['current_model_optimizer_seconds'] + active,
                  current_phase_optimizer_seconds=active,
                  original_plain_model_optimizer_seconds=previous_report['original_plain_model_optimizer_seconds'],
                  prior_sparse_conditional_confirmed_optimizer_seconds=previous_report['prior_sparse_conditional_confirmed_optimizer_seconds'],
                  prior_recurrent_actual_optimizer_seconds=previous_report['current_model_optimizer_seconds'],
                  budget_note='Cumulative1800 seconds includes an unsuccessful conditional topology experiment; that model is not an ancestor of these recurrent weights. This final model continues the separately trained1800-second plain recurrent checkpoint for current_model_optimizer_seconds.',
                  optimizer_steps=step, current_model_optimizer_steps=step,
                  selected_checkpoint_optimizer_seconds=best_active,
                  selected_checkpoint_step=best_step, start_utc=start_utc,
                  end_training_utc=end_training_utc, wall_seconds=time.monotonic() - start,
                  evaluation_seconds=evaluation_seconds,
                  source_weights_sha256=ledger['source_weights_sha256'],
                  prior_log_sha256=ledger['prior_log_sha256'],
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  corpus_sha256=hashlib.sha256((args.output / 'corpus.tsv').read_bytes()).hexdigest(),
                  split_examples={name: len(rows) for name, rows in splits.items()},
                  canonical_repeat=80, sparse_fan_in={'wh': 4, 'wo': 8},
                  selection_rule='All sparsity-valid checkpoints ranked by canonical TRAIN complete replies, then validation complete replies, then validation loss; no independent or legacy test selection.',
                  auxiliary_training_only_semantic_head='Encoder prompt state at SEP supervises reply category only during training; head discarded at export.',
                  activation_training_derivative='Softsign surrogate with nonzero derivative for saturated preactivation; integer clipped Q6 forward unchanged',
                  exposure_training='One in four batches teacher forced; other batches sample model-predicted predecessor tokens up to25% afterSEP.',
                  history=history, canonical=base.evaluate(network, canonical, device))
    for name, rows in splits.items():
        result[{'train': 'training', 'test': 'independent_test'}.get(name, name)] = base.evaluate(network, rows, device)
    (args.output / 'training-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(dict(event='finished', **{key: value for key, value in result.items()
          if key not in ('history', 'training', 'validation', 'independent_test', 'legacy_holdout', 'canonical')})), flush=True)
    print(json.dumps({name: {key: value for key, value in result[name].items() if key != 'outputs'}
                     for name in ('canonical', 'training', 'validation', 'independent_test', 'legacy_holdout')}), flush=True)

if __name__ == '__main__':
    main()
