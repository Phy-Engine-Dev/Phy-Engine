#!/usr/bin/env python3
"""Sparse low-precision recurrent student trained on offline local-teacher labels.

The topology is sparse from initialization, with an optional fixed identity
diagonal. It never greedily prunes an already dense hidden representation.
Teacher inference ends before this CUDA job starts; final inference is integer
neural hardware only. All validation/test prompts retain their original targets.
"""
from __future__ import annotations
import argparse
import collections
import datetime as dt
import hashlib
import json
import random
import signal
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import train_model_torch as base
import torch
import torch.nn.functional as F
from resource_guard import training_memory_receipt, record_worker, acquire_gpu_lock

CANONICAL = ('hi', 'hello', 'bye', 'thanks', 'how are you')
NAMES = ('wx', 'wh', 'bh', 'wo', 'bo')

def atomic_save(value, path):
    temporary = path.with_suffix(path.suffix + '.tmp')
    torch.save(value, temporary)
    temporary.replace(path)

def split_hash(rows):
    return hashlib.sha256(('\n'.join('\t'.join(row) for row in sorted(rows)) + '\n').encode()).hexdigest()

class Network(base.Network):
    def __init__(self, hidden, bits, fraction, recurrent_fan_in, output_fan_in,
                 fixed_diagonal, classes, seed):
        super().__init__(hidden, bits, fraction)
        self.fixed_diagonal = fixed_diagonal
        self.recurrent_fan_in = recurrent_fan_in
        self.output_fan_in = output_fan_in
        self.auxiliary = torch.nn.Linear(hidden, classes)
        generator = random.Random(seed)
        wh_mask = torch.zeros(hidden, hidden)
        for destination in range(hidden):
            candidates = [index for index in range(hidden) if index != destination]
            indices = generator.sample(candidates, recurrent_fan_in - 1 if fixed_diagonal else recurrent_fan_in)
            for source in indices: wh_mask[source, destination] = 1.
        wo_mask = torch.zeros(hidden, base.VOCAB)
        for destination in range(base.VOCAB):
            for source in generator.sample(range(hidden), output_fan_in):
                wo_mask[source, destination] = 1.
        self.register_buffer('wh_mask', wh_mask)
        self.register_buffer('wo_mask', wo_mask)
        self.register_buffer('identity', torch.eye(hidden))
        with torch.no_grad():
            self.wx.uniform_(-.5, .5)
            self.wh.uniform_(-.3, .3); self.wh.mul_(wh_mask)
            self.wo.uniform_(-.4, .4); self.wo.mul_(wo_mask)
            self.bh.zero_(); self.bo.zero_()

    def effective(self, qat):
        scale = 1 << self.frac
        lower, upper = -(1 << (self.bits - 1)), (1 << (self.bits - 1)) - 1
        result = []
        for name in NAMES:
            value = getattr(self, name)
            if name in ('wh', 'wo'): value = value * getattr(self, name + '_mask')
            if qat: value = base.quantize(value, scale, lower, upper)
            if name == 'wh' and self.fixed_diagonal:
                value = value + self.identity * (self.fixed_diagonal / scale)
            result.append(value)
        return tuple(result)

    def step(self, hidden, token, weights, qat):
        wx, wh, bh, _, _ = weights
        preactivation = hidden @ wh + wx[token] + bh
        actual = preactivation.clamp(-1., 63. / 64.)
        if qat: actual = torch.floor(actual * 64 + .5) / 64
        surrogate = preactivation / (1. + preactivation.abs())
        return actual.detach() + (surrogate - surrogate.detach())

    def forward_training(self, inputs, lengths, qat, sampling):
        weights = self.effective(qat)
        hidden = torch.zeros(inputs.shape[1], self.hidden, device=inputs.device)
        context = hidden.clone(); logits = []; preceding = inputs[0]
        for position, teacher_token in enumerate(inputs):
            token = teacher_token
            if sampling and position:
                replace = ((position > lengths + 1)
                           & (torch.rand(inputs.shape[1], device=inputs.device) < sampling))
                token = torch.where(replace, preceding, token)
            hidden = self.step(hidden, token, weights, qat)
            context = torch.where((position == lengths + 1)[:, None], hidden, context)
            scores = hidden @ weights[3] + weights[4]
            logits.append(scores)
            if sampling:
                permitted = scores.detach().clone()
                permitted[:, base.SEP] = float('-inf'); permitted[:, base.BOS] = float('-inf')
                preceding = permitted.argmax(-1)
        return torch.stack(logits), self.auxiliary(context)

    def exported(self):
        scale = 1 << self.frac
        result = {name: torch.floor(value.detach().cpu() * scale + .5).int().tolist()
                  for name, value in zip(NAMES, self.effective(True))}
        actual = [item for name in NAMES for row in result[name]
                  for item in (row if isinstance(row, list) else [row])]
        effective_bits = self.bits
        while min(actual) < -(1 << (effective_bits - 1)) or max(actual) >= (1 << (effective_bits - 1)):
            effective_bits += 1
        result.update(hidden=self.hidden, weight_bits=self.bits,
                      learned_weight_bits=self.bits, effective_weight_bits=effective_bits,
                      requires_hardwired_export=True, legacy_weight_rom_export_compatible=False,
                      weight_fraction_bits=self.frac,
                      weight_scale=scale, hidden_scale=64,
                      decoder='plain_recurrent_character_language_model',
                      structured_sparse_fan_in={'wh': self.recurrent_fan_in, 'wo': self.output_fan_in},
                      fixed_residual_diagonal=self.fixed_diagonal,
                      fixed_residual_note='Wh stores actual effective integer coefficients; fixed diagonal is not learned and may exceed the learned signed coefficient range. Export with the hardwired compiler, not a narrow signed weight ROM.')
        return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--teacher-data', type=Path, required=True)
    parser.add_argument('--teacher-report', type=Path, required=True)
    parser.add_argument('--teacher-holdout', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker-pid-file', type=Path)
    parser.add_argument('--device', type=int, default=0)
    parser.add_argument('--hidden', type=int, default=24)
    parser.add_argument('--weight-bits', type=int, default=3)
    parser.add_argument('--weight-fraction', type=int, default=2)
    parser.add_argument('--recurrent-fan-in', type=int, default=4)
    parser.add_argument('--output-fan-in', type=int, default=8)
    parser.add_argument('--fixed-diagonal', type=int, default=4)
    parser.add_argument('--seed', type=int, default=2045)
    parser.add_argument('--seconds', type=float, default=1800.)
    parser.add_argument('--resume', type=Path)
    parser.add_argument('--defer-heldout', action='store_true',
                        help='Seal all held-out evaluation until the cross-seed validation choice is frozen.')
    parser.add_argument('--teacher-repeat', type=int, default=2)
    parser.add_argument('--canonical-repeat', type=int, default=50)
    parser.add_argument('--eos-loss-weight', type=float, default=1.5)
    args = parser.parse_args()
    memory_start = training_memory_receipt()
    record_worker(args.worker_pid_file)
    assert args.hidden in (16, 24, 32)
    assert args.weight_bits in (3, 4, 5)
    assert args.fixed_diagonal in (0, (1 << args.weight_fraction) - 1, 1 << args.weight_fraction)
    assert args.seconds > 0
    assert 1 <= args.teacher_repeat <= 4 and 1 <= args.canonical_repeat <= 200
    assert 1. <= args.eos_loss_weight <= 3.
    args.output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1); torch.manual_seed(args.seed); torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = False
    device = torch.device('cuda', args.device); properties = torch.cuda.get_device_properties(device)
    assert 'V100' in properties.name
    gpu_lock = acquire_gpu_lock(str(properties.uuid))
    original = [tuple(line.split('\t')) for line in (ROOT / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name] for name in
              ('train', 'validation', 'test', 'legacy_holdout')}
    assert [len(rows) for rows in splits.values()] == [1583, 199, 234, 5]
    original_split_sha256 = split_hash(corpus)
    teacher_report = json.loads(args.teacher_report.read_text())
    assert teacher_report['passed'] and teacher_report['heldout_overlap'] == 0
    assert teacher_report['fixed_splits_sha256'] == original_split_sha256
    assert teacher_report['training_tsv_sha256'] == hashlib.sha256(args.teacher_data.read_bytes()).hexdigest()
    augmentation = [tuple(line.split('\t')) for line in args.teacher_data.read_text().splitlines() if line]
    teacher_holdout = [tuple(line.split('\t')) for line in args.teacher_holdout.read_text().splitlines() if line]
    assert teacher_report['teacher_holdout_tsv_sha256'] == hashlib.sha256(args.teacher_holdout.read_bytes()).hexdigest()
    assert all(len(row) == 3 and row[0] == 'teacher_holdout' for row in teacher_holdout)
    assert all(len(row) == 3 and row[0] == 'train' for row in augmentation)
    heldout = {row[1] for name in ('validation', 'test', 'legacy_holdout') for row in splits[name]}
    assert not heldout.intersection(row[1] for row in augmentation)
    assert len({row[1] for row in augmentation}) == len(augmentation)
    assert not {row[1] for row in augmentation}.intersection(row[1] for row in teacher_holdout)
    assert not heldout.intersection(row[1] for row in teacher_holdout)
    original_prompts = {row[1] for row in corpus}
    assert not original_prompts.intersection(row[1] for row in augmentation + teacher_holdout)
    assert len({row[1] for row in teacher_holdout}) == len(teacher_holdout)
    assert all(int(hashlib.sha256(row[1].encode()).hexdigest(), 16) % 5 != 0 for row in augmentation)
    assert all(int(hashlib.sha256(row[1].encode()).hexdigest(), 16) % 5 == 0 for row in teacher_holdout)
    for _, prompt, reply in augmentation + teacher_holdout:
        assert 0 < len(prompt) <= 48 and 0 < len(reply) <= 32
        assert set(prompt + reply) <= set(base.ALPHABET)
    training = splits['train'] + augmentation * args.teacher_repeat
    boost = set(CANONICAL) | {'who are you', 'what is your name', 'please help',
                              'can you chat', 'one plus one', 'thank you', 'hey'}
    training += [row for row in splits['train'] if row[1] in boost] * (args.canonical_repeat - 1)
    canonical = [row for row in splits['train'] if row[1] in CANONICAL]
    labels = {reply: index for index, reply in enumerate(sorted({row[2] for row in training}))}
    class_targets = torch.tensor([labels[row[2]] for row in training], device=device)
    x, y, mask = base.pack(training, device)
    lengths = torch.tensor([len(row[1]) for row in training], device=device)
    short_ids = torch.tensor([index for index, row in enumerate(training) if len(row[1]) <= 18], device=device)
    network = Network(args.hidden, args.weight_bits, args.weight_fraction,
                      args.recurrent_fan_in, args.output_fan_in, args.fixed_diagonal,
                      len(labels), args.seed).to(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=.002, weight_decay=1.e-5)
    resumed = None
    if args.resume:
        resumed = torch.load(args.resume, map_location='cpu', weights_only=False)
        expected = dict(hidden=args.hidden, bits=args.weight_bits, fraction=args.weight_fraction,
                        recurrent_fan_in=args.recurrent_fan_in, output_fan_in=args.output_fan_in,
                        fixed_diagonal=args.fixed_diagonal, seed=args.seed,
                        teacher_repeat=args.teacher_repeat, canonical_repeat=args.canonical_repeat,
                        eos_loss_weight=args.eos_loss_weight)
        assert resumed['architecture_args'] == expected
        assert resumed['teacher_data_sha256'] == hashlib.sha256(args.teacher_data.read_bytes()).hexdigest()
        assert resumed['teacher_holdout_sha256'] == hashlib.sha256(args.teacher_holdout.read_bytes()).hexdigest()
        assert resumed['fixed_splits_sha256'] == original_split_sha256
        assert resumed['requested_actual_training_seconds'] == args.seconds
        network.load_state_dict(resumed['state']); optimizer.load_state_dict(resumed['optimizer'])
        for state in optimizer.state.values():
            for key, value in state.items():
                if isinstance(value, torch.Tensor) and key != 'step': state[key] = value.to(device)
        torch.set_rng_state(resumed['cpu_rng']); torch.cuda.set_rng_state(resumed['cuda_rng'], device)
    (args.output / 'corpus.tsv').write_text('\n'.join('\t'.join(row) for row in corpus + augmentation) + '\n')
    (args.output / 'initial-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
    torch.cuda.synchronize(device); started = time.monotonic()
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    ledger = dict(start_utc=start_utc, requested_actual_training_seconds=args.seconds,
                  memory_cgroup_start=memory_start,
                  per_gpu_process_lock=gpu_lock.name,
                  gpu=properties.name, gpu_uuid=str(properties.uuid), torch_version=torch.__version__,
                  cuda_version=torch.version.cuda, seed=args.seed, hidden=args.hidden,
                  learned_weight_bits=args.weight_bits, weight_fraction_bits=args.weight_fraction,
                  fixed_residual_diagonal=args.fixed_diagonal,
                  effective_weight_bits=network.exported()['effective_weight_bits'],
                  requires_hardwired_export=True,
                  sparse_fan_in={'wh': args.recurrent_fan_in, 'wo': args.output_fan_in},
                  topology_initialization='Fixed sparse topology from scratch; seeded random off-diagonal connections and nonlearned fixed recurrent diagonal; no dense pruning.',
                  teacher_samples=len(augmentation), teacher_data_sha256=hashlib.sha256(args.teacher_data.read_bytes()).hexdigest(),
                  teacher_holdout_samples=len(teacher_holdout),
                  teacher_holdout_sha256=hashlib.sha256(args.teacher_holdout.read_bytes()).hexdigest(),
                  teacher_report_sha256=hashlib.sha256(args.teacher_report.read_bytes()).hexdigest(),
                  teacher_model=teacher_report['teacher_model'], teacher_runtime_dependency=False,
                  fixed_splits_sha256=original_split_sha256,
                  technique='Offline supervised teacher hard labels; no teacher probability/KL objective.',
                  canonical_repeat=args.canonical_repeat, teacher_repeat=args.teacher_repeat,
                  eos_loss_weight=args.eos_loss_weight,
                  activation_training_derivative='Softsign backward, clipped Q6 exact forward',
                  optimizer_time_definition='Synchronized optimizer work only, excluding validation and idle time')
    ledger.update(training_runtime='Reliable eager float32; no AMP, torch.compile or CUDA graphs',
                  optimizer_runtime='AdamW default eager implementation; no experimental optimizer branch')
    if args.resume:
        ledger.update(resume_checkpoint=str(args.resume),
                      resume_checkpoint_sha256=hashlib.sha256(args.resume.read_bytes()).hexdigest(),
                      confirmed_prior_optimizer_seconds=resumed['actual_optimizer_seconds'])
    (args.output / 'started.json').write_text(json.dumps(ledger, indent=2) + '\n')
    print(json.dumps(dict(event='started', **ledger)), flush=True)
    stopped = False
    def request_stop(_signum, _frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, request_stop); signal.signal(signal.SIGINT, request_stop)
    active = resumed['actual_optimizer_seconds'] if resumed else 0.
    phase_start_active = active
    step = resumed['step'] if resumed else 0
    history = []; evaluation_seconds = 0.
    next_eval = time.monotonic() + 30.; best = None; best_key = (-1, -1, -float('inf'))
    best_active = 0.; best_step = 0
    best_canon = best_validation = None
    if resumed and resumed.get('best') is not None:
        previous_best = resumed['best']
        best = previous_best['state']
        best_active, best_step = previous_best['actual_optimizer_seconds'], previous_best['step']
        old_canon, old_validation = previous_best['canonical'], previous_best['validation']
        best_key = (old_canon['exact_complete_replies'], old_validation['exact_complete_replies'],
                    -old_validation['negative_log_likelihood'])
        best_canon, best_validation = old_canon, old_validation
        atomic_save(previous_best, args.output / 'best.pt')
    def save_latest():
        selected = (dict(state=best, actual_optimizer_seconds=best_active, step=best_step,
                         canonical=best_canon, validation=best_validation)
                    if best is not None else None)
        atomic_save(dict(state=network.state_dict(), optimizer=optimizer.state_dict(),
                        actual_optimizer_seconds=active, step=step,
                        requested_actual_training_seconds=args.seconds,
                        fixed_splits_sha256=original_split_sha256, best=selected,
                        cpu_rng=torch.get_rng_state(), cuda_rng=torch.cuda.get_rng_state(device),
                        teacher_data_sha256=ledger['teacher_data_sha256'],
                        teacher_holdout_sha256=ledger['teacher_holdout_sha256'],
                        architecture_args=dict(hidden=args.hidden, bits=args.weight_bits,
                                               fraction=args.weight_fraction, recurrent_fan_in=args.recurrent_fan_in,
                                               output_fan_in=args.output_fan_in, fixed_diagonal=args.fixed_diagonal,
                                               seed=args.seed, teacher_repeat=args.teacher_repeat,
                                               canonical_repeat=args.canonical_repeat,
                                               eos_loss_weight=args.eos_loss_weight)), args.output / 'latest.pt')
    while active < args.seconds and not stopped:
        tick = time.monotonic(); qat = active >= min(60., args.seconds * .05)
        if active < 120.:
            ids = short_ids[torch.randint(len(short_ids), (128,), device=device)]
        else:
            ids = torch.randint(len(training), (128,), device=device)
        sampling = 0. if step % 4 == 0 or active < 300. else min(.25, (active - 300.) / 600. * .25)
        logits, auxiliary = network.forward_training(x[:, ids], lengths[ids], qat, sampling)
        selected_mask = mask[:, ids] * torch.where(y[:, ids] == base.EOS, args.eos_loss_weight, 1.)
        loss_matrix = F.cross_entropy(logits.flatten(0, 1), y[:, ids].flatten(),
                                      reduction='none').reshape_as(selected_mask)
        loss = (loss_matrix * selected_mask).sum() / selected_mask.sum()
        loss += .1 * F.cross_entropy(auxiliary, class_targets[ids])
        optimizer.zero_grad(set_to_none=True); loss.backward()
        torch.nn.utils.clip_grad_norm_(network.parameters(), 1.)
        progress = active / args.seconds
        for group in optimizer.param_groups:
            group['lr'] = .002 if progress < .6 else .001 if progress < .85 else .0004
        optimizer.step()
        scale = 1 << args.weight_fraction
        lower, upper = -(1 << (args.weight_bits - 1)) / scale, ((1 << (args.weight_bits - 1)) - 1) / scale
        with torch.no_grad():
            for name in NAMES:
                getattr(network, name).clamp_(lower, upper)
                if name in ('wh', 'wo'): getattr(network, name).mul_(getattr(network, name + '_mask'))
        torch.cuda.synchronize(device); active += time.monotonic() - tick; step += 1
        if time.monotonic() >= next_eval:
            evaluation_start = time.monotonic()
            validation = base.evaluate(network, splits['validation'], device)
            canon = base.evaluate(network, canonical, device)
            entry = dict(step=step, actual_optimizer_seconds=active, qat=qat,
                         sampling=sampling, loss=float(loss), canonical_exact=canon['exact_complete_replies'],
                         canonical_outputs=canon['outputs'],
                         validation={key: value for key, value in validation.items() if key != 'outputs'})
            history.append(entry); print(json.dumps(entry), flush=True)
            key = (canon['exact_complete_replies'], validation['exact_complete_replies'], -validation['negative_log_likelihood'])
            if qat and key > best_key:
                best_key = key
                best = {name: value.detach().cpu().clone() for name, value in network.state_dict().items()}
                best_active, best_step = active, step
                best_canon, best_validation = canon, validation
                atomic_save(dict(state=best, actual_optimizer_seconds=active, step=step,
                                 validation=validation, canonical=canon), args.output / 'best.pt')
                (args.output / 'candidate-weights.json').write_text(json.dumps(network.exported(), indent=2) + '\n')
            # A latest full state enables exact-time bounded continuation after
            # interruption. Optimizer state preserves training dynamics.
            save_latest()
            evaluation_seconds += time.monotonic() - evaluation_start
            next_eval = time.monotonic() + 30.
    end_training_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    save_latest()
    if best is None:
        best = {name: value.detach().cpu().clone() for name, value in network.state_dict().items()}
        best_active, best_step = active, step
    network.load_state_dict(best); weights = network.exported()
    lower, upper = -(1 << (args.weight_bits - 1)), (1 << (args.weight_bits - 1)) - 1
    for name in NAMES:
        matrix = weights[name]
        flat = [item for row in matrix for item in row] if isinstance(matrix[0], list) else matrix
        if name == 'wh' and args.fixed_diagonal:
            flat = [matrix[source][destination] for source in range(args.hidden)
                    for destination in range(args.hidden) if source != destination]
            assert all(matrix[index][index] == args.fixed_diagonal for index in range(args.hidden))
        assert all(lower <= value <= upper for value in flat)
    (args.output / 'weights.json').write_text(json.dumps(weights, indent=2) + '\n')
    result = dict(passed=not stopped and active >= args.seconds,
                  framework='PyTorch', torch_version=torch.__version__, cuda_version=torch.version.cuda,
                  gpu=properties.name, gpu_uuid=str(properties.uuid), seed=args.seed,
                  hidden=args.hidden, weight_bits=args.weight_bits,
                  weight_fraction_bits=args.weight_fraction,
                  fixed_residual_diagonal=args.fixed_diagonal,
                  learned_weight_bits=args.weight_bits,
                  effective_weight_bits=weights['effective_weight_bits'],
                  requires_hardwired_export=True,
                  architecture=f'Sparse quantized recurrent character neural network with nonlearned recurrent diagonal{args.fixed_diagonal}/{1 << args.weight_fraction}; topology sparse from initialization.',
                  requested_actual_training_seconds=args.seconds, actual_optimizer_seconds=active,
                  current_phase_optimizer_seconds=active - phase_start_active,
                  confirmed_prior_optimizer_seconds=phase_start_active,
                  optimizer_steps=step, start_utc=start_utc, end_training_utc=end_training_utc,
                  wall_seconds=time.monotonic() - started, evaluation_seconds=evaluation_seconds,
                  selected_checkpoint_optimizer_seconds=best_active, selected_checkpoint_step=best_step,
                  teacher_model=teacher_report['teacher_model'], teacher_examples=len(augmentation),
                  teacher_holdout_examples=len(teacher_holdout),
                  teacher_holdout_sha256=ledger['teacher_holdout_sha256'],
                  teacher_data_sha256=ledger['teacher_data_sha256'], teacher_report_sha256=ledger['teacher_report_sha256'],
                  fixed_splits_sha256=original_split_sha256,
                  technique=ledger['technique'], teacher_runtime_dependency=False,
                  sparse_fan_in=ledger['sparse_fan_in'], canonical_repeat=args.canonical_repeat,
                  teacher_repeat=args.teacher_repeat,
                  eos_loss_weight=args.eos_loss_weight,
                  distinct_training_reply_labels=len(labels), teacher_answer_diversity=teacher_report['answer_diversity'],
                  split_examples={name: len(rows) for name, rows in splits.items()},
                  selection_rule='Canonical TRAIN complete replies, then validation complete replies, then validation loss; independent and legacy tests excluded from checkpoint selection.',
                  auxiliary_training_only_semantic_head='Prompt state atSEP supervises response class during training; discarded at export.',
                  activation_training_derivative=ledger['activation_training_derivative'],
                  training_runtime=ledger['training_runtime'], optimizer_runtime=ledger['optimizer_runtime'],
                  metric_scopes={'next_token_accuracy': 'Teacher forced argmax across30 logits includingSEP/BOS; same scope as the accepted55.69% baseline.',
                                 'exact_complete_replies': 'Autoregressive greedy over28 legal output tokens, excludingSEP/BOS; requires naturalEOS and exact target text.',
                                 'teacher_holdout': 'Fixedhash20% new questions, sealed and never used for checkpoint selection.'},
                  corpus_sha256=hashlib.sha256((args.output / 'corpus.tsv').read_bytes()).hexdigest(),
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  memory_cgroup_start=memory_start, memory_cgroup_final=training_memory_receipt(),
                  history=history, canonical=base.evaluate(network, canonical, device))
    for name, rows in splits.items():
        key = {'train': 'training', 'test': 'independent_test'}.get(name, name)
        if (not result['passed'] or args.defer_heldout) and name in ('test', 'legacy_holdout'):
            result[key] = {'not_evaluated': 'Interrupted training; held-out tests remain sealed until the full optimizer budget completes.'}
        else:
            result[key] = base.evaluate(network, rows, device)
    result['teacher_training'] = base.evaluate(network, augmentation, device)
    result['teacher_holdout'] = (base.evaluate(network, teacher_holdout, device)
                                if result['passed'] and not args.defer_heldout
                                else {'not_evaluated': 'Sealed until training completes and cross-seed validation choice is frozen; never used for selection.'})
    result['canonical_product_eligible'] = result['canonical']['exact_complete_replies'] == len(canonical)
    result['heldout_evaluation_deferred'] = args.defer_heldout
    result['weights_sha256'] = hashlib.sha256((args.output / 'weights.json').read_bytes()).hexdigest()
    (args.output / 'training-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(dict(event='finished', **{key: value for key, value in result.items()
          if key not in ('history', 'training', 'validation', 'independent_test', 'legacy_holdout', 'canonical', 'teacher_training', 'teacher_holdout')})), flush=True)
    print(json.dumps({name: {key: value for key, value in result[name].items() if key != 'outputs'}
                     for name in ('canonical', 'training', 'validation', 'independent_test', 'legacy_holdout', 'teacher_training', 'teacher_holdout')}), flush=True)

if __name__ == '__main__':
    main()
