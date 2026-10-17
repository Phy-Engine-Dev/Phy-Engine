"""Read and verify the current training process's Linux memory cgroup."""
from __future__ import annotations
import sys
import os
import json
import signal
import time
import fcntl
from pathlib import Path

MEMORY_LIMIT = 16 * 1024 ** 3
V100_UUIDS = {'GPU-d9f81762-6dcc-0537-8ee0-06c789fb7287',
              'GPU-7b4e0d3c-dfbd-f789-1cc4-bdf0758ac37c'}

def training_memory_receipt():
    if sys.platform != 'linux':
        raise RuntimeError('training is permitted only inside the SSH Linux 16 GiB cgroup')
    root = Path('/sys/fs/cgroup')
    group = None
    for entry in Path('/proc/self/cgroup').read_text().splitlines():
        hierarchy, controllers, relative = entry.split(':', 2)
        if hierarchy == '0' and not controllers:
            group = root / relative.lstrip('/')
            break
    if group is None:
        raise RuntimeError('training requires a readable unified cgroup-v2 hierarchy')
    # Container cgroup namespaces may expose only their own resource boundary.
    # The host launcher separately verifies membership in the shared root parent.
    maximum = (group / 'memory.max').read_text().strip()
    swap = (group / 'memory.swap.max').read_text().strip()
    if maximum != str(MEMORY_LIMIT) or swap != '0':
        raise RuntimeError(f'training requires memory.max={MEMORY_LIMIT}, memory.swap.max=0; received {maximum}/{swap}')
    return dict(cgroup=str(group), memory_max=int(maximum), memory_swap_max=int(swap),
                memory_current=int((group / 'memory.current').read_text()),
                memory_peak=int((group / 'memory.peak').read_text()),
                memory_events=(group / 'memory.events').read_text().strip())

def acquire_gpu_lock(uuid):
    uuid = 'GPU-' + uuid.removeprefix('GPU-')
    if uuid not in V100_UUIDS:
        raise RuntimeError('training device UUID differs from the two authorized V100s')
    directory = Path(__file__).resolve().parents[1] / 'training/.gpu-locks'
    directory.mkdir(parents=True, exist_ok=True)
    handle = (directory / (uuid + '.lock')).open('a+')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise RuntimeError('another task-owned training process holds this V100')
    return handle  # Keep this handle alive until this worker exits.

def process_identity(pid):
    root = Path(f'/proc/{pid}')
    return dict(pid=pid,
                boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                start_ticks=root.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19],
                commandline=root.joinpath('cmdline').read_bytes().decode().split('\0')[:-1])

def record_worker(path):
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(process_identity(os.getpid()), indent=2) + '\n')
    temporary.replace(path)

def stop_recorded_worker(path, force, wait_seconds):
    training_memory_receipt()
    record = json.loads(path.read_text())
    if record['pid'] <= 1:
        raise RuntimeError('refusing to signal an invalid worker PID')
    try:
        actual = process_identity(record['pid'])
    except FileNotFoundError:
        return dict(already_exited=True, pid=record['pid'])
    if actual != record:
        return dict(already_exited=True, identity_changed=True, pid=record['pid'])
    permitted = {'train_distilled_tiny.py', 'finish_interrupted_experiments.py'}
    if not any(Path(part).name in permitted for part in actual['commandline']):
        raise RuntimeError('recorded process is not a task-owned training entry point')
    try:
        os.kill(record['pid'], signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        return dict(already_exited=True, pid=record['pid'])
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            if process_identity(record['pid']) != record:
                return dict(signalled=True, exited=True, pid=record['pid'])
        except FileNotFoundError:
            return dict(signalled=True, exited=True, pid=record['pid'])
        time.sleep(.1)
    return dict(signalled=True, exited=False, pid=record['pid'], signal='SIGKILL' if force else 'SIGTERM')

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--stop-worker', type=Path, required=True)
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--wait-seconds', type=float, default=30.)
    args = parser.parse_args()
    print(json.dumps(stop_recorded_worker(args.stop_worker, args.force, args.wait_seconds)))
