#!/usr/bin/env python3
"""Create this task's runtime user-systemd 16 GiB, zero-swap parent slice."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

UNIT = 'phyengine-chat-training16-20261014.slice'
LIMIT = 16 * 1024 ** 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'linux':
        raise RuntimeError('Create the resource boundary only on the SSH Linux host')
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    directory = runtime / 'systemd/user'
    directory.mkdir(parents=True, exist_ok=True)
    unit = directory / UNIT
    content = ('[Unit]\nDescription=Phy-Engine offline teacher and tiny students\n\n'
               '[Slice]\nMemoryAccounting=yes\nMemoryMax=16G\nMemorySwapMax=0\n')
    if unit.exists() and unit.read_text() != content:
        raise RuntimeError('An existing runtime unit differs from this task definition')
    unit.write_text(content)
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', '--user', 'start', UNIT], check=True)
    result = subprocess.run(['systemctl', '--user', 'show', UNIT, '--property=ControlGroup', '--value'],
                            check=True, text=True, capture_output=True)
    parent = Path('/sys/fs/cgroup') / result.stdout.strip().lstrip('/')
    fields = {name: (parent / name).read_text().strip() for name in
              ('memory.max', 'memory.swap.max', 'memory.current', 'memory.peak', 'memory.events')}
    if fields['memory.max'] != str(LIMIT) or fields['memory.swap.max'] != '0':
        raise RuntimeError('The actual kernel boundary does not match 16 GiB / zero swap')
    receipt = dict(passed=True, unit=UNIT, runtime_unit=str(unit), parent=str(parent),
                   fields=fields, shared_parent_total_memory_bytes=LIMIT, swap_bytes=0,
                   script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    main()
