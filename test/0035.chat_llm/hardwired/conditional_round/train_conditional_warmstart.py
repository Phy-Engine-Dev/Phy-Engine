#!/usr/bin/env python3
"""Bounded conditional QAT continuation, preserving accepted prompt context."""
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
sys.path.insert(0, str(ROOT / 'hardwired/distillation'))
import torch
import torch.nn.functional as F
import train_model_torch as base
import finetune_context_torch as prior
from model_contract import validate_model
from resource_guard_conditional import training_memory_receipt, record_worker, acquire_gpu_lock

NAMES = ('wx', 'wh', 'bh', 'wo', 'bo', 'wp', 'wc')
CANONICAL = ('hi', 'hello', 'bye', 'thanks', 'how are you')
ACCEPTED_SHA = '081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc'

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def split_hash(rows):
    return hashlib.sha256(('\n'.join('\t'.join(row) for row in sorted(rows)) + '\n').encode()).hexdigest()

def atomic_save(value, path):
    temporary = path.with_suffix(path.suffix + '.tmp')
    torch.save(value, temporary); temporary.replace(path)

def promoted_initial(initial, bits, fraction):
    validate_model(initial)
    assert initial['hidden'] == 16 and initial['weight_bits'] == 5 and initial['weight_fraction_bits'] == 4
    assert (bits, fraction) in ((5, 4), (6, 5))
    multiplier = 1 << (fraction - 4)
    result = dict(initial)
    for name in NAMES:
        value = initial[name]
        result[name] = ([[coefficient * multiplier for coefficient in row] for row in value]
                        if isinstance(value[0], list) else [coefficient * multiplier for coefficient in value])
    result.update(weight_bits=bits, learned_weight_bits=bits, effective_weight_bits=bits,
                  weight_fraction_bits=fraction, weight_scale=1 << fraction,
                  decoder='conditional_previous_character_and_reply_position',
                  hidden_scale=64, position_bits=6, independent_context_projection=True)
    for name in ('fixed_residual_diagonal', 'structured_sparse_fan_in', 'structured_sparse_matrices'):
        result.pop(name, None)
    validate_model(result)
    return result

class Network(prior.Network):
    def __init__(self, initial, classes, bits=5, fraction=4):
        super().__init__(initial, classes)
        self.bits, self.frac = bits, fraction
        # The legacy constructor initializes wc from wh. Restore independent wc.
        with torch.no_grad():
            self.wc.copy_(torch.tensor(initial['wc'], dtype=torch.float32) / initial['weight_scale'])

    def effective(self, qat):
        scale = 1 << self.frac
        low, high = -(1 << (self.bits - 1)), (1 << (self.bits - 1)) - 1
        return tuple(base.quantize(getattr(self, name), scale, low, high) if qat else getattr(self, name)
                     for name in NAMES)

    def decode(self, context, token, position, weights=None, qat=True):
        weights = self.effective(qat) if weights is None else weights
        position = torch.as_tensor(position, device=context.device)
        bits = ((position[..., None] >> torch.arange(6, device=context.device)) & 1).float()
        hidden = self.activate(context @ weights[6] + weights[0][token] + weights[2] + bits @ weights[5], qat)
        return hidden, hidden @ weights[3] + weights[4]

    def forward_training(self, inputs, lengths, bits, sampling):
        if not sampling:
            return self(inputs, lengths, bits, True)
        weights = self.effective(True)
        context = self.encode(inputs, lengths, weights, True)
        projection = context @ weights[6] + weights[2]
        preceding = inputs[0]; logits = []
        for position, teacher in enumerate(inputs):
            replace = ((position > lengths + 1)
                       & (torch.rand(inputs.shape[1], device=inputs.device) < sampling))
            token = torch.where(replace, preceding, teacher)
            hidden = self.activate(projection + weights[0][token] + bits[position] @ weights[5], True)
            scores = hidden @ weights[3] + weights[4]; logits.append(scores)
            permitted = scores.detach().clone()
            permitted[:, base.SEP] = float('-inf'); permitted[:, base.BOS] = float('-inf')
            preceding = permitted.argmax(-1)
        return torch.stack(logits), self.auxiliary(context)

    def exported(self):
        scale = 1 << self.frac
        result = {name: torch.floor(value.detach().cpu() * scale + .5).int().tolist()
                  for name, value in zip(NAMES, self.effective(True))}
        result.update(hidden=self.hidden, weight_bits=self.bits, learned_weight_bits=self.bits,
                      effective_weight_bits=self.bits, weight_fraction_bits=self.frac,
                      weight_scale=scale, hidden_scale=64,
                      decoder='conditional_previous_character_and_reply_position', position_bits=6,
                      independent_context_projection=True)
        validate_model(result)
        return result

def load_data(directory):
    original = [tuple(line.split('\t')) for line in (ROOT / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name] for name in
              ('train', 'validation', 'test', 'legacy_holdout')}
    assert [len(value) for value in splits.values()] == [1583, 199, 234, 5]
    report = json.loads((directory / 'teacher-data-report.json').read_text())
    train_path, held_path = directory / 'teacher-train.tsv', directory / 'teacher-holdout.tsv'
    train = [tuple(line.split('\t')) for line in train_path.read_text().splitlines() if line]
    held = [tuple(line.split('\t')) for line in held_path.read_text().splitlines() if line]
    assert report['passed'] and report['heldout_overlap'] == 0
    assert report['fixed_splits_sha256'] == split_hash(corpus)
    assert report['training_tsv_sha256'] == digest(train_path)
    assert report['teacher_holdout_tsv_sha256'] == digest(held_path)
    assert len(train) == 83 and len(held) == 21
    originals = {row[1] for row in corpus}
    assert not originals.intersection(row[1] for row in train + held)
    assert len({row[1] for row in train + held}) == len(train + held)
    for split, prompt, reply in train + held:
        assert (int(hashlib.sha256(prompt.encode()).hexdigest(), 16) % 5 == 0) == (split == 'teacher_holdout')
        assert split in ('train', 'teacher_holdout') and set(prompt + reply) <= set(base.ALPHABET)
        assert 0 < len(prompt) <= 48 and 0 < len(reply) <= 32
    assert all(row[0] == 'train' for row in train) and all(row[0] == 'teacher_holdout' for row in held)
    return corpus, splits, train, held, report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--initial', type=Path, required=True)
    parser.add_argument('--teacher-data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker-pid-file', type=Path)
    parser.add_argument('--device', type=int, required=True)
    parser.add_argument('--seed', type=int, choices=(2047, 2048), required=True)
    parser.add_argument('--seconds', type=float, default=1800.)
    parser.add_argument('--resume', type=Path)
    args = parser.parse_args()
    memory_start = training_memory_receipt(); record_worker(args.worker_pid_file)
    assert args.seconds == 1800.
    assert digest(args.initial) == ACCEPTED_SHA
    args.output.mkdir(parents=True, exist_ok=False)
    bits, fraction, teacher_repeat = (5, 4, 1) if args.seed == 2047 else (6, 5, 2)
    recipe = dict(seed=args.seed, bits=bits, fraction=fraction, teacher_repeat=teacher_repeat,
                  canonical_repeat=100, eos_loss_weight=1.5, auxiliary_weight=.05,
                  learning_rates=[.0006, .0003, .00015], sampling_max=.10, hidden=16)
    torch.set_num_threads(1); torch.manual_seed(args.seed); torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = False
    device = torch.device('cuda', args.device); properties = torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name
    gpu_lock = acquire_gpu_lock(str(properties.uuid))
    accepted = json.loads(args.initial.read_text()); initial = promoted_initial(accepted, bits, fraction)
    corpus, splits, teacher, teacher_held, teacher_report = load_data(args.teacher_data)
    boost = set(CANONICAL) | {'who are you', 'what is your name', 'please help', 'can you chat', 'one plus one', 'thank you', 'hey'}
    training = splits['train'] + teacher * teacher_repeat
    training += [row for row in splits['train'] if row[1] in boost] * 99
    canonical = [row for row in splits['train'] if row[1] in CANONICAL]
    labels = {reply: index for index, reply in enumerate(sorted({row[2] for row in training}))}
    targets = torch.tensor([labels[row[2]] for row in training], device=device)
    x, y, mask, lengths, position_bits = prior.pack(training, device)
    network = Network(initial, len(labels), bits, fraction).to(device)
    assert all(network.exported()[name] == initial[name] for name in NAMES)
    optimizer = torch.optim.AdamW(network.parameters(), lr=.0006, weight_decay=1.e-5)
    hashes = dict(initial_sha256=digest(args.initial), teacher_train_sha256=digest(args.teacher_data / 'teacher-train.tsv'),
                  teacher_holdout_sha256=digest(args.teacher_data / 'teacher-holdout.tsv'),
                  teacher_report_sha256=digest(args.teacher_data / 'teacher-data-report.json'),
                  original_splits_sha256=split_hash(corpus))
    resumed = torch.load(args.resume, map_location='cpu', weights_only=False) if args.resume else None
    if resumed:
        assert resumed['recipe'] == recipe and resumed['hashes'] == hashes and resumed['requested_seconds'] == args.seconds
        network.load_state_dict(resumed['state']); optimizer.load_state_dict(resumed['optimizer'])
        for state in optimizer.state.values():
            for key, value in state.items():
                if isinstance(value, torch.Tensor) and key != 'step': state[key] = value.to(device)
        torch.set_rng_state(resumed['cpu_rng']); torch.cuda.set_rng_state(resumed['cuda_rng'], device)
    active = resumed['active'] if resumed else 0.; step = resumed['step'] if resumed else 0
    prior_active = active
    canon = prior.evaluate(network, canonical, device)
    validation = prior.evaluate(network, splits['validation'], device)
    if not resumed:
        assert canon['exact_complete_replies'] == 5, 'warm-start canonical behavior differs from accepted baseline'
        assert validation['exact_complete_replies'] == 25, 'warm-start validation behavior differs from accepted baseline'
    rank = lambda c, v: (int(c['exact_complete_replies'] == 5), c['exact_complete_replies'],
                         v['exact_complete_replies'], -v['negative_log_likelihood'])
    best = resumed['best'] if resumed else dict(state={k:v.detach().cpu().clone() for k,v in network.state_dict().items()},
                canonical=canon, validation=validation, active=0., step=0)
    best_key = rank(best['canonical'], best['validation'])
    (args.output / 'initial-weights.json').write_text(json.dumps(initial, indent=2) + '\n')
    (args.output / 'candidate-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    atomic_save(best, args.output / 'best.pt')
    (args.output / 'corpus.tsv').write_text('\n'.join('\t'.join(row) for row in corpus + teacher) + '\n')
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat(); started = time.monotonic()
    ledger = dict(start_utc=start_utc, requested_actual_training_seconds=args.seconds,
                  seed=args.seed, recipe=recipe, hashes=hashes, confirmed_prior_optimizer_seconds=prior_active,
                  gpu_uuid=str(properties.uuid), gpu=properties.name, torch_version=torch.__version__,
                  cuda_version=torch.version.cuda, memory_cgroup_start=memory_start,
                  per_gpu_process_lock=gpu_lock.name, teacher_runtime_dependency=False,
                  initialization='All accepted tensors including independent Wc; 6/Q5 doubles every integer and scale exactly.',
                  derivative='Direct hardclip derivative and Q6 rounding straight-through; no softsign surrogate.',
                  initial_canonical=canon, initial_validation=validation)
    (args.output / 'started.json').write_text(json.dumps(ledger, indent=2) + '\n')
    print(json.dumps(dict(event='started', **{k:v for k,v in ledger.items() if k not in ('initial_canonical','initial_validation')})), flush=True)
    stopped = False
    def request_stop(_signum, _frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, request_stop); signal.signal(signal.SIGINT, request_stop)
    history = []; evaluation_seconds = 0.; next_eval = time.monotonic() + 30.
    def save_latest():
        atomic_save(dict(state=network.state_dict(), optimizer=optimizer.state_dict(),
                         active=active, step=step, best=best, recipe=recipe, hashes=hashes,
                         requested_seconds=args.seconds, cpu_rng=torch.get_rng_state(),
                         cuda_rng=torch.cuda.get_rng_state(device)), args.output / 'latest.pt')
    torch.cuda.synchronize(device)
    while active < args.seconds and not stopped:
        tick = time.monotonic(); ids = torch.randint(len(training), (192,), device=device)
        sampling = 0. if step % 4 == 0 or active < 300. else min(.10, (active - 300.) / 600. * .10)
        logits, auxiliary = network.forward_training(x[:, ids], lengths[ids], position_bits[:, ids], sampling)
        selected_mask = mask[:, ids] * torch.where(y[:, ids] == base.EOS, 1.5, 1.)
        losses = F.cross_entropy(logits.flatten(0,1), y[:,ids].flatten(), reduction='none').reshape_as(selected_mask)
        loss = (losses * selected_mask).sum() / selected_mask.sum() + .05 * F.cross_entropy(auxiliary, targets[ids])
        optimizer.zero_grad(set_to_none=True); loss.backward(); torch.nn.utils.clip_grad_norm_(network.parameters(), 1.)
        for group in optimizer.param_groups:
            group['lr'] = .0006 if active < 1080. else .0003 if active < 1530. else .00015
        optimizer.step()
        scale = 1 << fraction; low, high = -(1 << (bits - 1))/scale, ((1 << (bits - 1))-1)/scale
        with torch.no_grad():
            for name in NAMES: getattr(network, name).clamp_(low, high)
        torch.cuda.synchronize(device); active += time.monotonic() - tick; step += 1
        if time.monotonic() >= next_eval or active >= args.seconds:
            evaluation_start = time.monotonic()
            canon = prior.evaluate(network, canonical, device); validation = prior.evaluate(network, splits['validation'], device)
            entry = dict(step=step, actual_optimizer_seconds=active, sampling=sampling, loss=float(loss),
                         canonical_exact=canon['exact_complete_replies'], canonical_outputs=canon['outputs'],
                         validation={k:v for k,v in validation.items() if k!='outputs'})
            history.append(entry); print(json.dumps(entry), flush=True)
            key = rank(canon, validation)
            if key > best_key:
                best_key = key; best = dict(state={k:v.detach().cpu().clone() for k,v in network.state_dict().items()},
                                           canonical=canon, validation=validation, active=active, step=step)
                atomic_save(best, args.output / 'best.pt')
                (args.output / 'candidate-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
            save_latest(); evaluation_seconds += time.monotonic() - evaluation_start
            next_eval = time.monotonic() + 30.
    end_utc = dt.datetime.now(dt.timezone.utc).isoformat(); save_latest()
    network.load_state_dict(best['state']); exported = network.exported()
    (args.output / 'weights.json').write_text(json.dumps(exported, indent=2) + '\n')
    result = dict(passed=not stopped and active>=args.seconds, **ledger,
                  actual_optimizer_seconds=active, current_phase_optimizer_seconds=active-prior_active,
                  optimizer_steps=step, end_training_utc=end_utc, wall_seconds=time.monotonic()-started,
                  evaluation_seconds=evaluation_seconds, selected_checkpoint_optimizer_seconds=best['active'],
                  selected_checkpoint_step=best['step'], weight_bits=bits, weight_fraction_bits=fraction,
                  teacher_repeat=teacher_repeat, canonical_repeat=100, eos_loss_weight=1.5,
                  canonical=prior.evaluate(network, canonical, device), validation=prior.evaluate(network, splits['validation'], device),
                  teacher_training=prior.evaluate(network, teacher, device),
                  independent_test={'not_evaluated':'Sealed until cross-seed training/validation selection freezes.'},
                  legacy_holdout={'not_evaluated':'Sealed until cross-seed training/validation selection freezes.'},
                  teacher_holdout={'not_evaluated':'Sealed until cross-seed training/validation selection freezes.'},
                  weights_sha256=digest(args.output / 'weights.json'),
                  script_sha256=digest(Path(__file__)), memory_cgroup_final=training_memory_receipt(), history=history)
    result['canonical_product_eligible'] = result['canonical']['exact_complete_replies']==5
    (args.output / 'training-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(dict(event='finished', passed=result['passed'], seed=args.seed, actual_optimizer_seconds=active,
                         canonical_exact=result['canonical']['exact_complete_replies'], validation_exact=result['validation']['exact_complete_replies'])), flush=True)

if __name__ == '__main__': main()
