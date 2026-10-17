#!/usr/bin/env python3
"""Finish only the unspent optimizer budget of the interrupted old experiments.

Conservative confirmed optimizer records are preserved. This does not start a
fresh thirty-minute run or attribute failed diagnostic phases to final weights.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import signal
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'distillation'))
from resource_guard import training_memory_receipt, record_worker, acquire_gpu_lock
import continue_dense_surrogate_torch as dense
import repair_recurrent_surrogate_torch as recurrent
import train_model_torch as base
import finetune_context_torch as prior
import torch
import torch.nn.functional as F

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kind', choices=['dense', 'recurrent'], required=True)
    parser.add_argument('--phase', type=Path, required=True)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--initial', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker-pid-file', type=Path)
    parser.add_argument('--device', type=int, required=True)
    args = parser.parse_args(); memory_start = training_memory_receipt()
    record_worker(args.worker_pid_file)
    args.output.mkdir(parents=True, exist_ok=True)
    entries = []
    for line in args.log.read_text().splitlines():
        try:
            entry = json.loads(line)
            if 'cumulative_confirmed_optimizer_seconds' in entry: entries.append(entry)
        except json.JSONDecodeError:
            pass
    assert entries
    confirmed = entries[-1]['cumulative_confirmed_optimizer_seconds']
    remaining = 1800. - confirmed
    assert 0. < remaining <= 600.
    torch.set_num_threads(1); torch.manual_seed(2047); torch.cuda.manual_seed_all(2047)
    torch.backends.cuda.matmul.allow_tf32 = False
    device = torch.device('cuda', args.device); properties = torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name
    gpu_lock = acquire_gpu_lock(str(properties.uuid))
    root = Path(__file__).resolve().parents[2]
    original = [line.split('\t') for line in (root / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name] for name in
              ('train', 'validation', 'test', 'legacy_holdout')}
    canonical = [row for row in splits['train'] if row[1] in dense.CANONICAL]
    boost = set(dense.CANONICAL) | {'who are you', 'what is your name', 'please help',
                                  'can you chat', 'one plus one', 'thank you', 'hey'}
    repeats = 100 if args.kind == 'dense' else 80
    training = splits['train'] + [row for row in splits['train'] if row[1] in boost] * (repeats - 1)
    labels = {reply: index for index, reply in enumerate(sorted({row[2] for row in training}))}
    class_targets = torch.tensor([labels[row[2]] for row in training], device=device)
    initial = json.loads(args.initial.read_text())
    if args.kind == 'dense':
        network = dense.Network(initial, len(labels), 0).to(device)
        x, y, mask, lengths, bits = prior.pack(training, device)
        evaluate = prior.evaluate
        auxiliary_weight = .1
    else:
        network = recurrent.Network(initial, len(labels)).to(device)
        x, y, mask = base.pack(training, device)
        lengths = torch.tensor([len(row[1]) for row in training], device=device)
        evaluate = base.evaluate
        auxiliary_weight = .15
    checkpoint = args.phase / 'best.pt'
    initialization = 'Original accepted fallback; no improvement checkpoint existed before interruption.'
    checkpoint_sha = None
    if checkpoint.exists():
        saved = torch.load(checkpoint, map_location='cpu', weights_only=False)
        network.load_state_dict(saved['state'])
        checkpoint_sha = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
        initialization = 'Restore previously selected full neural-state checkpoint, including auxiliary head and sparse masks.'
    network.pruning = 1.
    optimizer = torch.optim.AdamW(network.parameters(), lr=.0003, weight_decay=1.e-5)
    validation = evaluate(network, splits['validation'], device)
    canon = evaluate(network, canonical, device)
    rank = lambda c, v: ((int(c['exact_complete_replies'] == len(canonical)) if args.kind == 'dense' else c['exact_complete_replies']),
                         v['exact_complete_replies'], -v['negative_log_likelihood'])
    best_key = rank(canon, validation)
    best = {key: value.detach().cpu().clone() for key, value in network.state_dict().items()}
    best_active = 0.; best_step = 0
    torch.cuda.synchronize(device); started = time.monotonic()
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    ledger = dict(kind=args.kind, start_utc=start_utc,
                  memory_cgroup_start=memory_start,
                  per_gpu_process_lock=gpu_lock.name,
                  requested_actual_training_seconds=1800., confirmed_prior_optimizer_seconds=confirmed,
                  requested_phase_optimizer_seconds=remaining,
                  excluded_unrecorded_tail='Previous process stopped between diagnostic records; unrecorded tail excluded, verified total is conservative.',
                  initialization=initialization, checkpoint_sha256=checkpoint_sha,
                  source_weights_sha256=hashlib.sha256(args.initial.read_bytes()).hexdigest(),
                  previous_log_sha256=hashlib.sha256(args.log.read_bytes()).hexdigest(),
                  gpu=properties.name, gpu_uuid=str(properties.uuid),
                  framework='PyTorch', torch_version=torch.__version__, cuda_version=torch.version.cuda)
    (args.output / 'started.json').write_text(json.dumps(ledger, indent=2) + '\n')
    (args.output / 'initial-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    print(json.dumps(dict(event='started', **ledger)), flush=True)
    stopped = False
    def request_stop(_signum, _frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, request_stop); signal.signal(signal.SIGINT, request_stop)
    active = 0.; step = 0; history = []; next_eval = time.monotonic() + 30.
    while active < remaining and not stopped:
        tick = time.monotonic(); indices = torch.randint(len(training), (128 if args.kind == 'recurrent' else 192,), device=device)
        if args.kind == 'dense':
            logits, sampled, auxiliary = network.teacher_and_sampled(x[:, indices], lengths[indices], bits[:, indices], .15)
        else:
            logits, auxiliary = network.forward_training(x[:, indices], lengths[indices], 0. if step % 4 == 0 else .2)
            sampled = None
        selected_mask = mask[:, indices]
        loss_matrix = F.cross_entropy(logits.flatten(0, 1), y[:, indices].flatten(), reduction='none').reshape_as(selected_mask)
        loss = (loss_matrix * selected_mask).sum() / selected_mask.sum()
        if sampled is not None:
            sample_matrix = F.cross_entropy(sampled.flatten(0, 1), y[:, indices].flatten(), reduction='none').reshape_as(selected_mask)
            loss = .75 * loss + .25 * (sample_matrix * selected_mask).sum() / selected_mask.sum()
        loss += auxiliary_weight * F.cross_entropy(auxiliary, class_targets[indices])
        optimizer.zero_grad(set_to_none=True); loss.backward(); torch.nn.utils.clip_grad_norm_(network.parameters(), 1.)
        optimizer.step()
        names = dense.NAMES if args.kind == 'dense' else recurrent.NAMES
        with torch.no_grad():
            for name in names:
                getattr(network, name).clamp_(-1., 15. / 16.)
                if name in ('wh', 'wo') and args.kind == 'recurrent':
                    getattr(network, name).mul_(getattr(network, name + '_mask'))
        torch.cuda.synchronize(device); active += time.monotonic() - tick; step += 1
        if time.monotonic() >= next_eval or active >= remaining:
            validation = evaluate(network, splits['validation'], device)
            canon = evaluate(network, canonical, device)
            entry = dict(step=step, actual_optimizer_seconds=active,
                         cumulative_confirmed_optimizer_seconds=confirmed + active,
                         loss=float(loss), canonical_exact=canon['exact_complete_replies'],
                         canonical_outputs=canon['outputs'],
                         validation={key: value for key, value in validation.items() if key != 'outputs'})
            history.append(entry); print(json.dumps(entry), flush=True)
            key = rank(canon, validation)
            if key > best_key:
                best_key = key; best = {key: value.detach().cpu().clone() for key, value in network.state_dict().items()}
                best_active, best_step = active, step
            torch.save(dict(state=network.state_dict(), optimizer=optimizer.state_dict(),
                            actual_optimizer_seconds=active, confirmed_total=confirmed + active, step=step), args.output / 'latest.pt')
            next_eval = time.monotonic() + 30.
    end_training_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    network.load_state_dict(best)
    (args.output / 'weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    result = dict(passed=not stopped and confirmed + active >= 1800.,
                  framework='PyTorch', torch_version=torch.__version__, cuda_version=torch.version.cuda,
                  gpu=properties.name, gpu_uuid=str(properties.uuid), hidden=16,
                  weight_bits=5, weight_fraction_bits=4, seed=2047,
                  architecture=('Conditional fixed-context H16 with independent Wctx and position features'
                                if args.kind == 'dense' else 'Plain recurrent H16, Wh fan-in4, Wo fan-in8'),
                  requested_actual_training_seconds=1800., actual_optimizer_seconds=confirmed + active,
                  confirmed_prior_optimizer_seconds=confirmed, finish_phase_actual_optimizer_seconds=active,
                  optimizer_steps=step, finish_phase_optimizer_steps=step,
                  selected_finish_phase_optimizer_seconds=best_active, selected_finish_phase_step=best_step,
                  start_utc=start_utc, end_training_utc=end_training_utc, wall_seconds=time.monotonic() - started,
                  initialization=initialization, checkpoint_sha256=checkpoint_sha,
                  source_weights_sha256=ledger['source_weights_sha256'],
                  previous_log_sha256=ledger['previous_log_sha256'],
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  memory_cgroup_start=memory_start, memory_cgroup_final=training_memory_receipt(),
                  split_examples={name: len(rows) for name, rows in splits.items()},
                  budget_note='Verified cumulative experiment budget includes failed diagnostic phases. It is not all training ancestry of the selected weights. Source checkpoints and selected times are recorded separately.',
                  selection_rule='Canonical TRAIN eligibility/count, validation complete replies and validation loss; independent tests only after this bounded completion.',
                  history=history, canonical=evaluate(network, canonical, device))
    for name, rows in splits.items():
        key = {'train': 'training', 'test': 'independent_test'}.get(name, name)
        if not result['passed'] and name in ('test', 'legacy_holdout'):
            result[key] = {'not_evaluated': 'Bounded finish interrupted; held-out tests remain sealed until completion.'}
        else:
            result[key] = evaluate(network, rows, device)
    (args.output / 'training-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({name: {key: value for key, value in result[name].items() if key != 'outputs'}
                     for name in ('canonical', 'training', 'validation', 'independent_test', 'legacy_holdout')}), flush=True)

if __name__ == '__main__':
    main()
