#!/usr/bin/env python3
"""Measure whole byte-terminal SAV costs for frozen fixed-weight candidates.

This is CPU synthesis screening only. It does not select model checkpoints or
establish functional acceptance. Candidate directories and accepted releases
are read without modification. Run in the assigned Linux synthesis cgroup.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cgroup():
    relative = next(line.split(':', 2)[2] for line in Path('/proc/self/cgroup').read_text().splitlines()
                    if line.startswith('0::'))
    path = Path('/sys/fs/cgroup') / relative.lstrip('/')
    return {'path': str(path), **{name: (path / name).read_text().strip()
                                for name in ('memory.max', 'memory.swap.max',
                                             'memory.current', 'memory.peak', 'memory.events')}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--candidates', type=Path, required=True)
    parser.add_argument('--names', nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--timeout', type=int, default=900)
    parser.add_argument('--required-memory-bytes', type=int, default=64 * 1024 ** 3)
    parser.add_argument('--limit', type=int, default=10000)
    args = parser.parse_args()
    repo, binary, candidates, output = (path.resolve() for path in
                                        (args.repo, args.binary, args.candidates, args.output))
    if output.exists():
        raise FileExistsError('Preserve earlier screening receipts')
    output.mkdir(parents=True)
    before = cgroup()
    assert int(before['memory.max']) == args.required_memory_bytes
    assert before['memory.swap.max'] == '0'
    report = {'scope': 'Actual whole automatic SAV area screening; functional and model-quality acceptance separate',
              'binary_sha256': sha(binary), 'cgroup_before': before,
              'area_limit': args.limit, 'candidates': [], 'passed': False}
    protected = {binary: sha(binary)}
    environment = os.environ.copy()
    environment['OMP_NUM_THREADS'] = '2'
    environment['LD_LIBRARY_PATH'] = ':'.join((str(binary.parent), str(repo / 'build-embedded'),
                                               environment.get('LD_LIBRARY_PATH', '')))
    exporter = repo / 'test/0035.chat_llm/export_chat.py'
    protected[exporter] = sha(exporter)
    try:
        for name in args.names:
            if Path(name).name != name:
                raise ValueError('Candidate names must be plain directory names')
            candidate = candidates / name
            core, top, weights = (candidate / part for part in ('chat_lm.v', 'chat_top.v', 'weights.json'))
            for path in (core, top, weights):
                protected[path] = sha(path)
            architecture = json.loads((candidate / 'architecture.json').read_text())
            target = output / name
            started = time.monotonic()
            command = ['python3', str(exporter), '--binary', str(binary), '--repo', str(repo),
                       '--source', str(top), '--output', str(target), '--levels', '4',
                       '--timeout', str(args.timeout), '--limit', '50000']
            completed = subprocess.run(command, cwd=repo, env=environment, text=True,
                                       capture_output=True, timeout=args.timeout + 30)
            (output / (name + '.log')).write_text(completed.stdout + completed.stderr)
            if completed.returncode:
                raise RuntimeError(f'Export failed for {name}; preserve {name}.log')
            exported = json.loads((target / 'export-summary.json').read_text())
            item = exported['exports'][0]
            automatic = item['automatic']
            assert exported['binary_sha256'] == report['binary_sha256']
            entry = {'name': name, 'core_sha256': protected[core], 'weights_sha256': protected[weights],
                     'manual_elements': item['elements'], 'automatic_elements': automatic['elements'],
                     'automatic_wires': automatic['wires'], 'within_10000': automatic['elements'] <= args.limit,
                     'subsequent_token_interval_static_cycles': architecture['reply_token_interval_cycles_without_backpressure'],
                     'first_output_compute_static_cycles': architecture['first_reply_compute_cycles'],
                     'area_only': True, 'seconds': round(time.monotonic() - started, 3),
                     'automatic_sav_sha256': item['automatic_sha256'], 'export_receipt_sha256': sha(target / 'export-summary.json')}
            report['candidates'].append(entry)
            (output / 'screening-summary.json').write_text(json.dumps(report, indent=2) + '\n')
            print(json.dumps(entry), flush=True)
        assert all(sha(path) == value for path, value in protected.items()), 'Frozen source or compiler changed'
        report['sources_sha256'] = {str(path): value for path, value in protected.items()}
        report['source_and_binary_stable'] = True
        report['passed'] = True
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        report['cgroup_after'] = cgroup()
        (output / 'screening-summary.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
