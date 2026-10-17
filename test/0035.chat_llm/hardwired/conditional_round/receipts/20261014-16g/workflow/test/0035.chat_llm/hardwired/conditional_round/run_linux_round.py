#!/usr/bin/env python3
"""Conditional round: train, freeze validation ranking, then area-gated evaluate."""
from __future__ import annotations
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import signal
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'hardwired/distillation'))
import run_linux_pipeline as shared

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def metadata_sources(repo, teacher_data):
    model = repo / 'test/0035.chat_llm'
    paths = list((model / 'hardwired/conditional_round').glob('*.py')) + [
        model / 'train_model_torch.py', model / 'finetune_context_torch.py',
        model / 'hardwired/model_contract.py', model / 'hardwired/distillation/resource_guard.py',
        model / 'hardwired/distillation/run_linux_pipeline.py', model / 'hardwired/distillation/evaluate_frozen.py',
        model / 'hardwired/verification/prove_conditional_forward.py',
        model / 'hardwired/verification/verify_hardwired.py', model / 'model/weights.json',
        model / 'model/corpus.tsv', model / 'model/training_corpus.tsv']
    paths += [teacher_data / name for name in ('teacher-train.tsv', 'teacher-holdout.tsv', 'teacher-data-report.json')]
    return {str(path.relative_to(repo)): digest(path) for path in paths}

def selected_rank(item):
    return (int(item['canonical_exact'] == 5), item['canonical_exact'], item['validation_exact'],
            -item['validation_negative_log_likelihood'], -item['seed'])

def artifact_path(value, manifest):
    path = Path(value)
    return path if path.is_absolute() else manifest.parent / path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('proof', 'train', 'evaluate'), required=True)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--teacher-data', type=Path, required=True)
    parser.add_argument('--framework-container', required=True)
    parser.add_argument('--framework-engine', choices=('podman', 'docker'), default='podman')
    parser.add_argument('--container-python', default='python3')
    parser.add_argument('--required-cgroup-parent', type=Path, required=True)
    parser.add_argument('--proof-device', default='cpu', choices=('cpu', 'cuda:0'))
    parser.add_argument('--proof-receipt', type=Path)
    parser.add_argument('--training-run', type=Path)
    parser.add_argument('--area-manifest', type=Path)
    parser.add_argument('--resume-2047', type=Path)
    parser.add_argument('--resume-2048', type=Path)
    args = parser.parse_args()
    if sys.platform != 'linux': raise RuntimeError('only SSH Linux execution is permitted')
    def interrupt(signum, _frame): raise InterruptedError(f'interrupted by signal {signum}')
    signal.signal(signal.SIGTERM, interrupt)
    args.repo = args.repo.resolve(); args.output = args.output.resolve(); args.teacher_data = args.teacher_data.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    lock_path = args.repo / 'results/chat-gpu-training-20261014/.training-pipeline.lock'
    with lock_path.open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        model = args.repo / 'test/0035.chat_llm'; scripts = model / 'hardwired/conditional_round'
        before = metadata_sources(args.repo, args.teacher_data)
        shared.write_json(args.output / 'source-before.sha256.json', before)
        accepted_sha = digest(model / 'model/weights.json')
        metadata = shared.inspect(args.framework_engine, args.framework_container)
        if (metadata.get('Config', {}).get('Labels') or {}).get('phy-engine.task') != 'chat-distillation':
            raise RuntimeError('root must supply the task-owned framework')
        receipt = shared.limits(metadata, args.required_cgroup_parent)
        translate = lambda path: shared.container_path(metadata, path)
        command = lambda script: [args.framework_engine, 'exec', args.framework_container, args.container_python, translate(script)]
        shared.write_json(args.output / 'cgroup-start.json', receipt)
        if args.stage == 'proof':
            if args.proof_device != 'cpu': shared.require_idle_gpus()
            shared.run(command(model / 'hardwired/verification/prove_conditional_forward.py') + [
                '--device', args.proof_device, '--output', translate(args.output / 'forward-proof.json')])
        elif args.stage == 'train':
            if not args.proof_receipt: raise RuntimeError('a completed root-reviewed initialization proof receipt is required')
            proof = json.loads(args.proof_receipt.read_text())
            if not proof['passed']: raise RuntimeError('initialization/forward proof did not pass')
            for protected in (scripts / 'train_conditional_warmstart.py', model / 'model/weights.json',
                model / 'hardwired/verification/prove_conditional_forward.py',
                model / 'hardwired/verification/verify_hardwired.py', model / 'hardwired/model_contract.py',
                model / 'finetune_context_torch.py', model / 'train_model_torch.py'):
                assert proof['sources_sha256'][translate(protected)] == digest(protected), 'proof source drift'
            assert proof['memory_max'] == shared.MEMORY_LIMIT and proof['memory_swap_max'] == 0
            metadata, receipt = shared.framework(args.framework_engine, args.framework_container,
                                                 args.required_cgroup_parent, args.container_python)
            shared.write_json(args.output / 'cgroup-start.json', receipt)
            commands = []
            for seed, device, resume in [(2047, 0, args.resume_2047), (2048, 1, args.resume_2048)]:
                arguments = command(scripts / 'train_conditional_warmstart.py') + [
                    '--initial', translate(model / 'model/weights.json'), '--teacher-data', translate(args.teacher_data),
                    '--output', translate(args.output / f'student-{seed}'), '--device', str(device),
                    '--seed', str(seed), '--seconds', '1800']
                if resume: arguments += ['--resume', translate(resume)]
                commands.append((f'student-{seed}', arguments))
            shared.parallel_commands(commands, args.output, Path(receipt['cgroup']), args.required_cgroup_parent,
                                     args.framework_engine, args.framework_container, translate,
                                     scripts / 'resource_guard_conditional.py', args.container_python)
            if metadata_sources(args.repo, args.teacher_data) != before: raise RuntimeError('training source/data drift')
            candidates = []
            for seed in (2047, 2048):
                folder = args.output / f'student-{seed}'; report = json.loads((folder / 'training-report.json').read_text())
                assert report['passed'] and report['actual_optimizer_seconds'] >= 1800.
                candidates.append(dict(seed=seed, weights=f'student-{seed}/weights.json',
                    weights_sha256=digest(folder / 'weights.json'), training_report_sha256=digest(folder / 'training-report.json'),
                    canonical_exact=report['canonical']['exact_complete_replies'], validation_exact=report['validation']['exact_complete_replies'],
                    validation_negative_log_likelihood=report['validation']['negative_log_likelihood'],
                    actual_optimizer_seconds=report['actual_optimizer_seconds'], selected_checkpoint_optimizer_seconds=report['selected_checkpoint_optimizer_seconds'],
                    weight_bits=report['weight_bits'], weight_fraction_bits=report['weight_fraction_bits']))
            candidates.sort(key=selected_rank, reverse=True)
            shared.write_json(args.output / 'validation-ranking.json', dict(
                candidates=candidates, ranking_frozen_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                accepted_baseline_sha256=accepted_sha, teacher_holdout_sha256=digest(args.teacher_data / 'teacher-holdout.tsv'),
                proof_receipt_sha256=digest(args.proof_receipt), source_maps_equal=True,
                selection_uses_only_train_and_validation=True, heldout_evaluation_not_started=True,
                declared_area_rule='Among candidates with five canonical TRAIN replies and actual equivalent whole SAV <=10000, select highest pre-frozen validation rank. Never switch on test results.'))
        else:
            if not args.training_run or not args.area_manifest: raise RuntimeError('frozen training run and root actual-area manifest are required')
            ranking_path = args.training_run / 'validation-ranking.json'; ranking = json.loads(ranking_path.read_text())
            assert before == json.loads((args.training_run / 'source-before.sha256.json').read_text()), 'training-to-evaluation source/data drift'
            assert ranking['heldout_evaluation_not_started'] and ranking['selection_uses_only_train_and_validation']
            assert ranking['accepted_baseline_sha256'] == accepted_sha
            assert ranking['teacher_holdout_sha256'] == digest(args.teacher_data / 'teacher-holdout.tsv')
            manifest = json.loads(args.area_manifest.read_text()); entries = {entry['seed']: entry for entry in manifest['candidates']}
            eligible = []; audited = []
            for candidate in ranking['candidates']:
                weights_path = args.training_run / candidate['weights']
                assert digest(weights_path) == candidate['weights_sha256']
                entry = entries[candidate['seed']]; assert entry['weights_sha256'] == candidate['weights_sha256']
                valid_variants = []
                for variant in entry['variants']:
                    assert type(variant['whole_sav_components']) is int and variant['whole_sav_components'] > 0
                    for kind in ('sav', 'core', 'binary', 'equivalence_report'):
                        path = artifact_path(variant[kind + '_path'], args.area_manifest)
                        assert digest(path) == variant[kind + '_sha256']
                    if variant['whole_sav_components'] <= 10000 and variant['equivalence_passed'] is True:
                        valid_variants.append(variant)
                audited.append(dict(seed=candidate['seed'], valid_variants=valid_variants))
                if candidate['canonical_exact'] == 5 and valid_variants:
                    eligible.append({**candidate, 'weights': str(weights_path.resolve()), 'actual_area_variants': valid_variants})
            shared.write_json(args.output / 'actual-area-audit.json', dict(manifest_sha256=digest(args.area_manifest), candidates=audited))
            if not eligible: raise RuntimeError('no canonical-eligible candidate has proven actual whole SAV <=10000; held-outs remain sealed')
            eligible.sort(key=selected_rank, reverse=True); chosen = eligible[0]
            candidates = [{**candidate, 'weights': translate(args.training_run / candidate['weights'])} for candidate in ranking['candidates']]
            selection = dict(selected_seed=chosen['seed'], candidates=candidates,
                frozen_utc=dt.datetime.now(dt.timezone.utc).isoformat(), selection_uses_only_train_and_validation=True,
                canonical_product_eligible=True, actual_whole_sav_area_eligible=True,
                validation_ranking_sha256=digest(ranking_path), actual_area_manifest_sha256=digest(args.area_manifest),
                accepted_baseline_sha256=accepted_sha, teacher_holdout_sha256=ranking['teacher_holdout_sha256'],
                selected_actual_area_variants=chosen['actual_area_variants'], no_test_based_switching=True)
            shared.write_json(args.output / 'validation-selection.json', selection)
            shared.run(command(model / 'hardwired/distillation/evaluate_frozen.py') + [
                '--selection', translate(args.output / 'validation-selection.json'),
                '--teacher-holdout', translate(args.teacher_data / 'teacher-holdout.tsv'),
                '--output', translate(args.output / 'final-evaluation'), '--device', 'cpu'])
        after = metadata_sources(args.repo, args.teacher_data)
        shared.write_json(args.output / 'source-after.sha256.json', after)
        assert before == after and accepted_sha == digest(model / 'model/weights.json')
        shared.write_json(args.output / 'cgroup-final.json', shared.limits(metadata, args.required_cgroup_parent))
        shared.write_json(args.output / 'pipeline-summary.json', dict(passed=True, stage=args.stage,
            source_maps_equal=True, accepted_model_preserved=True, memory_limit_bytes=shared.MEMORY_LIMIT,
            memory_swap_max=0, heldout_opened=args.stage=='evaluate', no_automatic_model_promotion=True))

if __name__ == '__main__': main()
