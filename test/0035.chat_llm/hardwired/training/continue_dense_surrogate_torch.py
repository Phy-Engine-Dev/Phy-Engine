#!/usr/bin/env python3
"""Continue the accepted integer neural network, with a fixed sparse experiment.

The sparse experiment prunes incoming Wh/Wctx/Wo connections to four per
destination. The resulting weights retain the existing integer-network format.
Both experiments use fixed original splits, actual synchronized optimizer time,
and validation-only checkpoint ranking. No runtime response table is generated.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import train_model_torch as base
import finetune_context_torch as prior
import torch
import torch.nn.functional as F

NAMES = ('wx', 'wh', 'bh', 'wo', 'bo', 'wp', 'wc')
CANONICAL = ['hi', 'hello', 'bye', 'thanks', 'how are you']

class Network(prior.Network):
    def __init__(self, initial, classes, fan_in):
        super().__init__(initial, classes)
        # The old repair constructor initializes Wctx from Wh. A continuation
        # must instead preserve the independently learned accepted Wctx.
        with torch.no_grad():
            self.wc.copy_(torch.tensor(initial['wc']) / initial['weight_scale'])
        self.fan_in = fan_in
        self.pruning = 0.0 if fan_in else 1.0
        for name in ('wh', 'wc', 'wo'):
            values = getattr(self, name).detach().abs()
            mask = torch.ones_like(values)
            if fan_in:
                mask.zero_()
                indices = torch.argsort(values, dim=0, descending=True,
                                        stable=True)[:fan_in]
                mask.scatter_(0, indices, 1.)
            self.register_buffer(name + '_mask', mask)

    @staticmethod
    def activate(preactivation, qat):
        actual = preactivation.clamp(-1., 63. / 64.)
        if qat:
            actual = torch.floor(actual * 64 + .5) / 64
        surrogate = preactivation / (1. + preactivation.abs())
        return actual.detach() + (surrogate - surrogate.detach())

    def effective(self, qat):
        weights = []
        for name in NAMES:
            parameter = getattr(self, name)
            if name in ('wh', 'wc', 'wo'):
                mask = getattr(self, name + '_mask')
                parameter = parameter * (1. - self.pruning * (1. - mask))
            weights.append(base.quantize(parameter, 16, -16, 15) if qat else parameter)
        return tuple(weights)

    def exported(self):
        result = {name: torch.floor(weight.detach().cpu() * 16 + .5)
                  .clamp(-16, 15).int().tolist()
                  for name, weight in zip(NAMES, self.effective(True))}
        result.update(hidden=self.hidden, weight_bits=5,
                      weight_fraction_bits=4, weight_scale=16, hidden_scale=64,
                      decoder='conditional_previous_character_and_reply_position',
                      position_bits=6, independent_context_projection=True)
        if self.fan_in:
            result['structured_sparse_fan_in'] = self.fan_in
            result['structured_sparse_matrices'] = ['wh', 'wc', 'wo']
        return result

    def teacher_and_sampled(self, inputs, lengths, bits, sampling):
        weights = self.effective(True)
        context = self.encode(inputs, lengths, weights, True)
        preactivation = ((context @ weights[6])[None, :, :]
                         + weights[2] + bits @ weights[5])
        hidden = self.activate(preactivation + weights[0][inputs], True)
        logits = hidden @ weights[3] + weights[4]
        if not sampling:
            return logits, None, self.auxiliary(context)
        # One-step on-policy predecessor perturbation supplies recovery loss
        # where teacher forcing would otherwise always provide a correct token.
        scores = logits.detach().clone()
        scores[:, :, base.SEP] = float('-inf')
        scores[:, :, base.BOS] = float('-inf')
        predicted = scores.argmax(-1)
        preceding = torch.cat([inputs[:1], predicted[:-1]], dim=0)
        positions = torch.arange(inputs.shape[0], device=inputs.device)[:, None]
        replace = ((positions > lengths[None, :] + 1)
                   & (torch.rand_like(inputs, dtype=torch.float) < sampling))
        perturbed = torch.where(replace, preceding, inputs)
        sampled_hidden = self.activate(preactivation + weights[0][perturbed], True)
        sampled_logits = sampled_hidden @ weights[3] + weights[4]
        return logits, sampled_logits, self.auxiliary(context)

def metrics_without_outputs(metric):
    return {key: value for key, value in metric.items() if key != 'outputs'}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--initial', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--device', type=int, required=True)
    parser.add_argument('--seconds', type=float, default=1800.)
    parser.add_argument('--phase-log', type=Path, required=True)
    parser.add_argument('--fan-in', type=int, default=0)
    parser.add_argument('--seed', type=int, default=2041)
    args = parser.parse_args()
    assert args.fan_in == 0
    prior_entries = []
    for line in args.phase_log.read_text().splitlines():
        try:
            entry = json.loads(line)
            if 'actual_optimizer_seconds' in entry: prior_entries.append(entry)
        except json.JSONDecodeError:
            pass
    assert prior_entries
    confirmed_prior = prior_entries[-1]['actual_optimizer_seconds']
    requested = args.seconds - confirmed_prior
    assert requested > 0
    args.output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = False
    device = torch.device('cuda', args.device)
    properties = torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name, properties.name
    initial = json.loads(args.initial.read_text())
    assert initial['hidden'] == 16 and initial['weight_bits'] == 5
    assert 'wc' in initial and initial['weight_fraction_bits'] == 4
    corpus_file = Path(__file__).resolve().parents[2] / 'model/corpus.tsv'
    original = [line.split('\t') for line in corpus_file.read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name]
              for name in ('train', 'validation', 'test', 'legacy_holdout')}
    assert [len(splits[name]) for name in splits] == [1583, 199, 234, 5]
    # Retain demo examples without the prior 200x canonical domination.
    boost = set(CANONICAL) | {'who are you', 'what is your name', 'please help',
                              'can you chat', 'one plus one', 'thank you', 'hey'}
    training = splits['train'] + [row for row in splits['train'] if row[1] in boost] * 99
    canonical = [row for row in splits['train'] if row[1] in CANONICAL]
    labels = {reply: i for i, reply in enumerate(sorted({row[2] for row in training}))}
    class_labels = torch.tensor([labels[row[2]] for row in training], device=device)
    network = Network(initial, len(labels), args.fan_in).to(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=.0012, weight_decay=1.e-5)
    x, y, mask, lengths, bits = prior.pack(training, device)
    (args.output / 'corpus.tsv').write_text('\n'.join('\t'.join(row) for row in corpus) + '\n')
    (args.output / 'initial-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    if args.fan_in:
        network.pruning = 1.
        (args.output / 'initial-sparse-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
        network.pruning = 0.
    torch.cuda.synchronize(device)
    start = time.monotonic()
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    ledger = dict(start_utc=start_utc, requested_actual_training_seconds=args.seconds,
                  requested_phase_optimizer_seconds=requested,
                  prior_dense_confirmed_optimizer_seconds=confirmed_prior,
                  prior_unrecorded_tail='Excluded after last30-second diagnostic record; experiment total is a conservative lower bound.',
                  prior_log_sha256=hashlib.sha256(args.phase_log.read_bytes()).hexdigest(),
                  gpu=properties.name, gpu_uuid=str(properties.uuid),
                  torch_version=torch.__version__, cuda_version=torch.version.cuda,
                  source_weights_sha256=hashlib.sha256(args.initial.read_bytes()).hexdigest(),
                  source_initialization='All accepted learned matrices preserved, including independent Wctx',
                  seed=args.seed, canonical_repeat=100, sparse_fan_in=args.fan_in,
                  activation_training_derivative='Softsign surrogate; clipped Q6 forward values unchanged',
                  prune_actual_seconds=min(300., args.seconds * .2) if args.fan_in else 0.,
                  auxiliary_training_only_head=True,
                  optimizer_time_definition='Elapsed synchronized optimizer steps only; excludes evaluation and idle time')
    (args.output / 'started.json').write_text(json.dumps(ledger, indent=2) + '\n')
    print(json.dumps(dict(event='started', **ledger)), flush=True)
    active = 0.; steps = 0; evaluations = 0.; history = []
    next_eval = start + 30.; best = None; best_key = (-1, -1, -float('inf'))
    best_metric = None; best_step = 0; best_active = 0.
    # Initial accepted dense checkpoint participates in validation ranking.
    if not args.fan_in:
        validation = prior.evaluate(network, splits['validation'], device)
        canon = prior.evaluate(network, canonical, device)
        best_key = (int(canon['exact_complete_replies'] == len(canonical)),
                    validation['exact_complete_replies'], -validation['negative_log_likelihood'])
        best = {key: value.detach().cpu().clone() for key, value in network.state_dict().items()}
        best_metric = dict(validation=validation, canonical=canon)
    while active < requested:
        tick = time.monotonic()
        if args.fan_in:
            network.pruning = min(1., active / ledger['prune_actual_seconds'])
        progress = active / requested
        sampling = .15
        ids = torch.randint(len(training), (192,), device=device)
        logits, sampled_logits, aux = network.teacher_and_sampled(x[:, ids], lengths[ids], bits[:, ids], sampling)
        selected_mask = mask[:, ids]
        losses = F.cross_entropy(logits.flatten(0, 1), y[:, ids].flatten(),
                                 reduction='none').reshape_as(selected_mask)
        loss = (losses * selected_mask).sum() / selected_mask.sum()
        if sampled_logits is not None:
            sampled_loss = F.cross_entropy(sampled_logits.flatten(0, 1), y[:, ids].flatten(),
                                            reduction='none').reshape_as(selected_mask)
            loss = .75 * loss + .25 * (sampled_loss * selected_mask).sum() / selected_mask.sum()
        loss += .1 * F.cross_entropy(aux, class_labels[ids])
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(network.parameters(), 1.)
        for group in optimizer.param_groups:
            group['lr'] = .0007 if progress < .65 else .0003
        optimizer.step()
        with torch.no_grad():
            for name in NAMES:
                getattr(network, name).clamp_(-1., 15. / 16.)
                if args.fan_in and network.pruning == 1. and name in ('wh', 'wc', 'wo'):
                    getattr(network, name).mul_(getattr(network, name + '_mask'))
        torch.cuda.synchronize(device)
        active += time.monotonic() - tick; steps += 1
        if time.monotonic() >= next_eval:
            evaluation_start = time.monotonic()
            validation = prior.evaluate(network, splits['validation'], device)
            canon = prior.evaluate(network, canonical, device)
            entry = dict(step=steps, actual_optimizer_seconds=active, loss=float(loss),
                         cumulative_confirmed_optimizer_seconds=confirmed_prior + active,
                         pruning=network.pruning, sampling=sampling,
                         canonical_exact=canon['exact_complete_replies'],
                         canonical_outputs=canon['outputs'],
                         validation=metrics_without_outputs(validation))
            history.append(entry); print(json.dumps(entry), flush=True)
            eligible = (not args.fan_in or network.pruning == 1.)
            key = (int(canon['exact_complete_replies'] == len(canonical)),
                   validation['exact_complete_replies'], -validation['negative_log_likelihood'])
            if eligible and key > best_key:
                best_key = key
                best = {key: value.detach().cpu().clone() for key, value in network.state_dict().items()}
                best_metric = dict(validation=validation, canonical=canon)
                best_step, best_active = steps, active
                checkpoint = dict(state=best, optimizer_seconds=active, step=steps, **best_metric)
                torch.save(checkpoint, args.output / 'best.pt')
                weights = network.exported()
                (args.output / 'candidate-weights.json').write_text(json.dumps(weights, indent=2) + '\n')
            evaluations += time.monotonic() - evaluation_start
            next_eval = time.monotonic() + 30.
    assert best is not None
    end_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    network.load_state_dict(best)
    network.pruning = 1.
    weights = network.exported()
    (args.output / 'weights.json').write_text(json.dumps(weights, indent=2) + '\n')
    sparse_counts = {}
    for name in ('wh', 'wc', 'wo'):
        sparse_counts[name] = [sum(row[col] != 0 for row in weights[name])
                               for col in range(len(weights[name][0]))]
        if args.fan_in:
            assert max(sparse_counts[name]) <= args.fan_in
    result = dict(passed=True, framework='PyTorch', torch_version=torch.__version__,
                  cuda_version=torch.version.cuda, gpu=properties.name,
                  gpu_uuid=str(properties.uuid), seed=args.seed, hidden=16,
                  weight_bits=5, weight_fraction_bits=4,
                  architecture='Quantized Elman encoder, independent fixed context projection, character and reply-position conditional neural decoder',
                  requested_actual_training_seconds=args.seconds,
                  actual_optimizer_seconds=confirmed_prior + active, optimizer_steps=steps,
                  current_model_optimizer_seconds=active,
                  prior_dense_confirmed_optimizer_seconds=confirmed_prior,
                  experiment_budget_note='Earlierdensecontinuationisadiagnosticexperiment,notancestoroftheseresumedacceptedweights.Currentmodelcontinuesaccepted2400-secondmodelonlyforcurrent_model_optimizer_seconds.',
                  evaluation_seconds=evaluations, wall_seconds=time.monotonic() - start,
                  start_utc=start_utc, end_training_utc=end_utc,
                  selected_checkpoint_optimizer_seconds=best_active,
                  selected_checkpoint_step=best_step,
                  source_weights_sha256=ledger['source_weights_sha256'],
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  corpus_sha256=hashlib.sha256((args.output / 'corpus.tsv').read_bytes()).hexdigest(),
                  split_examples={name: len(rows) for name, rows in splits.items()},
                  canonical_repeat=100, sparse_fan_in=args.fan_in,
                  activation_training_derivative='Softsign surrogate; clipped Q6 forward values unchanged',
                  sparse_nonzero_fan_in=sparse_counts,
                  selection_rule='Among hard-mask-valid checkpoints, require all five canonical TRAIN replies if any eligible checkpoint achieves them; rank by validation complete replies then validation loss. Independent and legacy tests are evaluated only after training.',
                  auxiliary_training_only_semantic_head='Supervise encoder response category during training only; discarded at export. Runtime remains integer neural inference.',
                  on_policy_training='Teacher-forced token loss plus 25% one-step predicted-predecessor recovery loss; predecessor sampling reaches30%',
                  history=history, canonical=prior.evaluate(network, canonical, device))
    for name, rows in splits.items():
        result[{'train': 'training', 'test': 'independent_test'}.get(name, name)] = prior.evaluate(network, rows, device)
    (args.output / 'training-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(dict(event='finished', **{key: value for key, value in result.items()
          if key not in ('history', 'training', 'validation', 'independent_test', 'legacy_holdout', 'canonical')})), flush=True)
    print(json.dumps({name: metrics_without_outputs(result[name]) for name in
                     ('canonical', 'training', 'validation', 'independent_test', 'legacy_holdout')}), flush=True)

if __name__ == '__main__':
    main()
