#!/usr/bin/env python3
"""One reviewable Linux entry point for offline data and bounded CUDA training.

This never creates, starts or stops the teacher. Root coordinates teacher
availability. CUDA phases require both V100s to be released, a 16GiB/zero-swap
framework inside the root-provided shared cgroup and an exclusive pipeline lock.
The root-provided task-owned framework must already be running; this entry point
does not create or start any container. Held-out metrics are deferred
until a validation-only cross-seed selection manifest has been frozen.
"""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

V100_UUIDS = {'GPU-d9f81762-6dcc-0537-8ee0-06c789fb7287',
              'GPU-7b4e0d3c-dfbd-f789-1cc4-bdf0758ac37c'}
MEMORY_LIMIT = 16 * 1024 ** 3
OWNERSHIP_LABEL = ('phy-engine.task', 'chat-distillation')

def run(arguments, **kwargs):
    return subprocess.run(arguments, check=True, text=True, **kwargs)

def output(arguments):
    return run(arguments, capture_output=True).stdout.strip()

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def inspect(engine, name):
    return json.loads(output([engine, 'inspect', name]))[0]

def write_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n'); temporary.replace(path)

def cgroup_path(pid):
    for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines():
        hierarchy, controllers, path = line.split(':', 2)
        if hierarchy == '0' and not controllers:
            return Path('/sys/fs/cgroup') / path.lstrip('/')
    raise RuntimeError('cgroup-v2 path unavailable')

def memory_receipt(path):
    maximum = int((path / 'memory.max').read_text().strip())
    swap = int((path / 'memory.swap.max').read_text().strip())
    if maximum != MEMORY_LIMIT or swap != 0:
        raise RuntimeError(f'actual cgroup must be 16 GiB / zero swap; received {maximum}/{swap}: {path}')
    return dict(cgroup=str(path), memory_max=maximum, memory_swap_max=swap,
                memory_events=(path / 'memory.events').read_text().strip(),
                memory_peak=int((path / 'memory.peak').read_text().strip()))

def limits(metadata, required_parent):
    if not metadata['State']['Running']:
        raise RuntimeError('the supplied container is not running')
    path = cgroup_path(metadata['State']['Pid'])
    required_parent = required_parent.resolve()
    if not required_parent.is_relative_to(Path('/sys/fs/cgroup')):
        raise RuntimeError('the required shared parent must be a real cgroup-v2 path')
    if not path.resolve().is_relative_to(required_parent):
        raise RuntimeError(f'container lies outside root-provided shared cgroup: {path} / {required_parent}')
    receipt = memory_receipt(path)
    receipt.update(container_id=metadata['Id'], shared_parent=memory_receipt(required_parent))
    return receipt

def container_path(metadata, host_path):
    host_path = Path(host_path).resolve()
    for mount in sorted(metadata['Mounts'], key=lambda item: len(item['Source']), reverse=True):
        try:
            relative = host_path.relative_to(Path(mount['Source']))
        except ValueError:
            continue
        return str(Path(mount['Destination']) / relative)
    raise RuntimeError(f'host path is not mounted into container: {host_path}')

def gpu_applications():
    rows = output(['nvidia-smi', '--query-compute-apps=gpu_uuid,pid,used_gpu_memory',
                   '--format=csv,noheader,nounits'])
    return [dict(uuid=columns[0].strip(), pid=int(columns[1].strip()), memory_mib=columns[2].strip())
            for columns in csv.reader(rows.splitlines()) if columns and columns[0].strip() in V100_UUIDS]

def require_idle_gpus():
    active = gpu_applications()
    if active:
        raise RuntimeError('V100s are already occupied; refusing concurrent/repeated training: ' + json.dumps(active))

def framework(engine, name, required_parent, container_python):
    if not name:
        raise RuntimeError('root must explicitly supply the new running 16 GiB framework container')
    require_idle_gpus()
    metadata = inspect(engine, name)
    labels = metadata.get('Config', {}).get('Labels') or {}
    if labels.get(OWNERSHIP_LABEL[0]) != OWNERSHIP_LABEL[1]:
        raise RuntimeError('framework container lacks the task-owned chat-distillation label')
    if not metadata['State']['Running']:
        raise RuntimeError('root must start the new task-owned framework before this stage')
    receipt = limits(metadata, required_parent)
    source = ('import json,torch;torch.set_num_threads(1);'
              'assert torch.cuda.device_count()==2;'
              'g=[torch.cuda.get_device_properties(i) for i in range(2)];'
              'assert all("V100" in p.name for p in g);'
              'print(json.dumps({"torch":torch.__version__,"cuda":torch.version.cuda,'
              '"gpus":[{"index":i,"name":p.name,"uuid":str(p.uuid)} for i,p in enumerate(g)]}))')
    receipt['framework'] = json.loads(output([engine, 'exec', name, container_python, '-c', source]))
    found = {'GPU-' + item['uuid'].removeprefix('GPU-') for item in receipt['framework']['gpus']}
    if found != V100_UUIDS:
        raise RuntimeError('framework GPU UUIDs differ from the two authorized V100s')
    require_idle_gpus()
    return metadata, receipt

def telemetry(stop, directory, cgroup, shared_parent):
    path = directory / 'gpu-telemetry.csv'
    fields = 'timestamp,index,uuid,name,utilization.gpu,memory.used,temperature.gpu,power.draw'
    with path.open('w') as handle:
        handle.write(output(['nvidia-smi', '--query-gpu=' + fields, '--format=csv']) + '\n')
        handle.flush()
        while not stop.wait(5.):
            handle.write(output(['nvidia-smi', '--query-gpu=' + fields, '--format=csv,noheader']) + '\n')
            handle.flush()
            write_json(directory / 'cgroup-progress.json', dict(
                utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                memory_peak=int((cgroup / 'memory.peak').read_text()),
                memory_current=int((cgroup / 'memory.current').read_text()),
                memory_events=(cgroup / 'memory.events').read_text().strip(),
                shared_parent=dict(memory_current=int((shared_parent / 'memory.current').read_text()),
                    **memory_receipt(shared_parent))))

def parallel_commands(commands, directory, cgroup, shared_parent, engine, container, translate, guard, container_python):
    stop = threading.Event()
    monitor = threading.Thread(target=telemetry, args=(stop, directory, cgroup, shared_parent), daemon=True)
    processes = []; handles = []; records = []
    monitor.start()
    try:
        for label, arguments in commands:
            handle = (directory / (label + '.log')).open('w'); handles.append(handle)
            record = directory / (label + '.worker.json')
            process = subprocess.Popen(arguments + ['--worker-pid-file', translate(record)],
                                       stdout=handle, stderr=subprocess.STDOUT)
            processes.append((label, process)); records.append((label, process, record))
        codes = {label: process.wait() for label, process in processes}
        write_json(directory / 'exit-status.json', codes)
        if any(code for code in codes.values()):
            raise RuntimeError('one bounded worker failed; consult its preserved log: ' + json.dumps(codes))
    except BaseException:
        # Convert the first interrupt into graceful worker shutdown; further
        # interrupts cannot release the lock before that shutdown is confirmed.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        cleanup = {}
        for label, process, record in records:
            # Imports occur before main creates the identity marker. Retain the
            # lock while waiting for either that marker or a failed exec client.
            deadline = time.monotonic() + 30.
            while not record.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.1)
            if record.exists():
                command = [engine, 'exec', container, container_python, translate(guard),
                           '--stop-worker', translate(record), '--wait-seconds', '30']
                # An engine/connection failure must not orphan a worker and
                # unlock a duplicate launch. Preserve diagnostics and retain
                # the lock until an identity-checked exit is confirmed.
                while True:
                    try:
                        receipt = json.loads(output(command))
                        if receipt.get('exited') is False:
                            receipt = json.loads(output(command + ['--force']))
                        cleanup[label] = receipt
                        write_json(directory / 'interruption-cleanup.json', cleanup)
                        if receipt.get('exited') is not False:
                            break
                    except (subprocess.SubprocessError, OSError, ValueError) as error:
                        cleanup[label] = dict(exit_not_confirmed=True, error=str(error))
                        write_json(directory / 'interruption-cleanup.json', cleanup)
                        try:
                            if not inspect(engine, container)['State']['Running']:
                                cleanup[label] = dict(exited=True, container_stopped=True)
                                write_json(directory / 'interruption-cleanup.json', cleanup)
                                break
                        except (subprocess.SubprocessError, OSError, ValueError):
                            pass
                    time.sleep(5.)
            # If a startup marker never appeared, wait for this owned exec to
            # finish instead of orphaning it and releasing the pipeline lock.
            process.wait()
        write_json(directory / 'interruption-cleanup.json', cleanup)
        raise
    finally:
        stop.set(); monitor.join(timeout=10.)
        for handle in handles: handle.close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['teacher', 'finish-old', 'students'], required=True)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--teacher-data', type=Path)
    parser.add_argument('--teacher-container')
    parser.add_argument('--teacher-engine', default='podman', choices=['podman'])
    parser.add_argument('--framework-container')
    parser.add_argument('--framework-engine', default='docker', choices=['docker', 'podman'])
    parser.add_argument('--container-python', default='python3',
                        help='Python executable inside both task-owned containers; default python3.')
    parser.add_argument('--required-cgroup-parent', type=Path, required=True,
                        help='Root-provided shared 16 GiB / zero-swap cgroup-v2 parent, under /sys/fs/cgroup.')
    parser.add_argument('--resume-2045', type=Path)
    parser.add_argument('--resume-2046', type=Path)
    args = parser.parse_args()
    if sys.platform != 'linux':
        raise RuntimeError('execute only on SSH Linux; local testing/training is prohibited')
    def request_interrupt(signum, _frame):
        raise InterruptedError(f'pipeline received signal {signum}; stopping owned workers')
    signal.signal(signal.SIGTERM, request_interrupt)
    args.repo = args.repo.resolve(); args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    lock_path = args.repo / 'results/chat-gpu-training-20261014/.training-pipeline.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a+') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError('another pipeline owns the active training lock')
        model = args.repo / 'test/0035.chat_llm'
        scripts = model / 'hardwired/distillation'
        source_paths = list(scripts.glob('*.py')) + [
            model / 'train_model_torch.py', model / 'finetune_context_torch.py',
            model / 'hardwired/model_contract.py', model / 'model/weights.json',
            model / 'model/corpus.tsv', model / 'model/training_corpus.tsv',
            model / 'hardwired/verification/prove_student_forward.py',
            model / 'hardwired/verification/verify_hardwired.py']
        if args.stage == 'finish-old':
            source_paths += list((model / 'hardwired/training').glob('*.py'))
        if args.stage == 'students' and args.teacher_data:
            source_paths += [args.teacher_data.resolve() / name for name in
                             ('teacher-train.tsv', 'teacher-holdout.tsv', 'teacher-data-report.json')]
        source_before = {str(path.relative_to(args.repo)): digest(path) for path in source_paths}
        accepted_baseline_sha256 = digest(model / 'model/weights.json')
        write_json(args.output / 'source-before.sha256.json', source_before)
        if args.stage == 'teacher':
            if not args.teacher_container:
                raise RuntimeError('root must provide an already running teacher container')
            metadata = inspect(args.teacher_engine, args.teacher_container)
            write_json(args.output / 'teacher-cgroup-start.json', limits(metadata, args.required_cgroup_parent))
            teacher_group = cgroup_path(metadata['State']['Pid'])
            for application in gpu_applications():
                if not cgroup_path(application['pid']).is_relative_to(teacher_group):
                    raise RuntimeError('a nonteacher V100 workload is active; refusing concurrent teacher generation')
            script = container_path(metadata, scripts / 'generate_teacher_data.py')
            target = container_path(metadata, args.output / 'teacher-data')
            run([args.teacher_engine, 'exec', args.teacher_container, args.container_python, '-u', script,
                 '--base-url', 'http://127.0.0.1:8000/v1', '--model', 'qwen38-27b',
                 '--output', target, '--target-examples', '128', '--max-requests', '16',
                 '--answer-max-requests', '16', '--max-output-tokens', '1024'])
            write_json(args.output / 'teacher-cgroup-final.json', limits(metadata, args.required_cgroup_parent))
            if not json.loads((args.output / 'teacher-data/teacher-data-report.json').read_text())['passed']:
                raise RuntimeError('teacher requests completed but did not produce a valid distilled dataset')
        else:
            engine = args.framework_engine
            metadata, receipt = framework(engine, args.framework_container, args.required_cgroup_parent, args.container_python)
            write_json(args.output / 'training-cgroup-start.json', receipt)
            translate = lambda path: container_path(metadata, path)
            container = args.framework_container
            if args.stage == 'finish-old':
                previous = args.repo / 'results/chat-gpu-training-20261014/hardwired-20261013'
                commands = []
                for kind, phase, initial, device in [
                    ('dense', 'dense-softclip', model / 'model/weights.json', 0),
                    ('recurrent', 'recurrent-4x8-softclip', previous / 'recurrent-4x8/weights.json', 1)]:
                    target = args.output / kind
                    commands.append((kind, [engine, 'exec', container, args.container_python, '-u',
                        translate(model / 'hardwired/training/finish_interrupted_experiments.py'),
                        '--kind', kind, '--phase', translate(previous / phase),
                        '--log', translate(previous / (phase + '.log')), '--initial', translate(initial),
                        '--output', translate(target), '--device', str(device)]))
                parallel_commands(commands, args.output, Path(receipt['cgroup']), args.required_cgroup_parent,
                                  engine, container, translate, scripts / 'resource_guard.py', args.container_python)
                if digest(model / 'model/weights.json') != accepted_baseline_sha256:
                    raise RuntimeError('accepted baseline changed during training; refusing frozen held-out evaluation')
                for kind in ('dense', 'recurrent'):
                    report = json.loads((args.output / kind / 'training-report.json').read_text())
                    if not report['passed'] or report['actual_optimizer_seconds'] < 1800.:
                        raise RuntimeError('the old interrupted experiment has not finished its remaining budget')
            else:
                if not args.teacher_data:
                    raise RuntimeError('finished offline teacher dataset directory is required')
                data = args.teacher_data.resolve()
                teacher_report = json.loads((data / 'teacher-data-report.json').read_text())
                if not teacher_report['passed'] or teacher_report['teacher_training_examples'] < 32 or teacher_report['teacher_holdout_examples'] < 8:
                    raise RuntimeError('teacher dataset is incomplete or too small for the bounded student experiment')
                # Proofs precede optimizer timing. No test prompt is used here.
                proof = model / 'hardwired/verification/prove_student_forward.py'
                run([engine, 'exec', container, args.container_python, translate(proof), '--device', 'cpu',
                     '--output', translate(args.output / 'forward-proof-cpu.json')])
                run([engine, 'exec', container, args.container_python, translate(proof), '--device', 'cuda:0',
                     '--output', translate(args.output / 'forward-proof-v100.json')])
                require_idle_gpus()
                commands = []
                recipes = [(2045, 0, 4, 2, 50, 1.5, args.resume_2045), (2046, 1, 3, 1, 80, 2., args.resume_2046)]
                for seed, device, diagonal, repeat, canonical, eos, resume in recipes:
                    target = args.output / f'student-{seed}'
                    if (target / 'training-report.json').exists():
                        raise RuntimeError('use a fresh output directory; refusing to overwrite a prior run')
                    command = [engine, 'exec', container, args.container_python, '-u', translate(scripts / 'train_distilled_tiny.py'),
                               '--teacher-data', translate(data / 'teacher-train.tsv'),
                               '--teacher-report', translate(data / 'teacher-data-report.json'),
                               '--teacher-holdout', translate(data / 'teacher-holdout.tsv'),
                               '--output', translate(target), '--device', str(device), '--seed', str(seed),
                               '--hidden', '24', '--weight-bits', '3', '--weight-fraction', '2',
                               '--recurrent-fan-in', '4', '--output-fan-in', '8', '--fixed-diagonal', str(diagonal),
                               '--teacher-repeat', str(repeat), '--canonical-repeat', str(canonical),
                               '--eos-loss-weight', str(eos), '--seconds', '1800', '--defer-heldout']
                    if resume: command += ['--resume', translate(resume)]
                    commands.append((f'student-{seed}', command))
                parallel_commands(commands, args.output, Path(receipt['cgroup']), args.required_cgroup_parent,
                                  engine, container, translate, scripts / 'resource_guard.py', args.container_python)
                if digest(model / 'model/weights.json') != accepted_baseline_sha256:
                    raise RuntimeError('accepted baseline changed during student training; refusing held-out evaluation')
                current_sources = {str(path.relative_to(args.repo)): digest(path) for path in source_paths}
                if current_sources != source_before:
                    raise RuntimeError('source or dataset drift occurred; refusing cross-seed selection and held-out evaluation')
                candidates = []
                for seed, *_rest in recipes:
                    folder = args.output / f'student-{seed}'
                    report = json.loads((folder / 'training-report.json').read_text())
                    if not report['passed'] or report['actual_optimizer_seconds'] < 1800.:
                        raise RuntimeError('a student has not completed1800actual optimizer seconds')
                    candidates.append(dict(seed=seed, weights=f'student-{seed}/weights.json',
                        weights_sha256=digest(folder / 'weights.json'), report_sha256=digest(folder / 'training-report.json'),
                        canonical_exact=report['canonical']['exact_complete_replies'],
                        validation_exact=report['validation']['exact_complete_replies'],
                        validation_negative_log_likelihood=report['validation']['negative_log_likelihood'],
                        actual_optimizer_seconds=report['actual_optimizer_seconds'],
                        teacher_repeat=report['teacher_repeat'], canonical_repeat=report['canonical_repeat'],
                        fixed_residual_diagonal=report['fixed_residual_diagonal'],
                        eos_loss_weight=report['eos_loss_weight']))
                selected = max(candidates, key=lambda item: (item['canonical_exact'], item['validation_exact'],
                                                           -item['validation_negative_log_likelihood'], -item['seed']))
                selection = dict(selected_seed=selected['seed'], candidates=candidates,
                    frozen_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                    selection_uses_only_train_and_validation=True,
                    canonical_product_eligible=selected['canonical_exact'] == 5,
                    teacher_holdout_sha256=digest(data / 'teacher-holdout.tsv'),
                    accepted_baseline_sha256=accepted_baseline_sha256,
                    rule='Canonical TRAIN eligibility/count then fixed199validation complete replies and loss; never test or teacher holdout.')
                write_json(args.output / 'validation-selection.json', selection)
                # Evaluation happens only after this manifest freezes selection.
                run([engine, 'exec', container, args.container_python, translate(scripts / 'evaluate_frozen.py'),
                     '--selection', translate(args.output / 'validation-selection.json'),
                     '--teacher-holdout', translate(data / 'teacher-holdout.tsv'),
                     '--output', translate(args.output / 'final-evaluation'), '--device', 'cpu'])
            write_json(args.output / 'training-cgroup-final.json', limits(metadata, args.required_cgroup_parent))
        source_after = {str(path.relative_to(args.repo)): digest(path) for path in source_paths}
        write_json(args.output / 'source-after.sha256.json', source_after)
        if source_before != source_after:
            raise RuntimeError('source drift occurred during the run; preserve diagnostics and rerun with frozen source')
        write_json(args.output / 'pipeline-summary.json', dict(
            passed=True, stage=args.stage, source_frozen=True,
            memory_limit_bytes=MEMORY_LIMIT, memory_swap_max=0,
            shared_cgroup_parent=str(args.required_cgroup_parent),
            teacher_runtime_dependency=False, final_actual_sav_area_and_equivalence_still_required=True))

if __name__ == '__main__':
    main()
