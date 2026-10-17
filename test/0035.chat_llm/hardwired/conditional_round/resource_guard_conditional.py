"""New-round ownership guard; previous round's helpers remain immutable."""
from __future__ import annotations
import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'distillation'))
from resource_guard import training_memory_receipt, record_worker, acquire_gpu_lock, process_identity

def stop_worker(path, force, wait_seconds):
    training_memory_receipt(); record = json.loads(path.read_text())
    assert record['pid'] > 1
    try:
        actual = process_identity(record['pid'])
    except FileNotFoundError:
        return dict(already_exited=True, pid=record['pid'])
    if actual != record:
        return dict(already_exited=True, identity_changed=True, pid=record['pid'])
    if not any(Path(part).name == 'train_conditional_warmstart.py' for part in actual['commandline']):
        raise RuntimeError('refusing to signal a process outside this conditional round')
    try:
        os.kill(record['pid'], signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        return dict(already_exited=True, pid=record['pid'])
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            if process_identity(record['pid']) != record:
                return dict(exited=True, pid=record['pid'])
        except FileNotFoundError:
            return dict(exited=True, pid=record['pid'])
        time.sleep(.1)
    return dict(exited=False, pid=record['pid'])

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stop-worker', type=Path, required=True)
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--wait-seconds', type=float, default=30.)
    args = parser.parse_args(); print(json.dumps(stop_worker(args.stop_worker, args.force, args.wait_seconds)))
