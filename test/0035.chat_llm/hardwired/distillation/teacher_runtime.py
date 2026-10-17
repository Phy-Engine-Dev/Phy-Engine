#!/usr/bin/env python3
"""Operate only this task's bounded Podman teacher on the SSH Linux host.

The launch record is explicit argv, without shell interpolation. Existing
containers are never replaced. Failed services retain their diagnostic logs.
Use status before start, and unload the teacher before starting CUDA students.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

OWNER = 'phy-engine-offline-chat-distillation-20261014'
MEMORY_LIMIT = 16 * 1024 ** 3


def option(argv, name):
    """Read either --option value or --option=value without shell parsing."""
    matches = []
    for index, value in enumerate(argv):
        if value == name:
            if index + 1 == len(argv):
                raise RuntimeError(f'Missing value for {name}')
            matches.append(argv[index + 1])
        elif value.startswith(name + '='):
            matches.append(value.split('=', 1)[1])
    if len(matches) != 1:
        raise RuntimeError(f'Expected exactly one {name}')
    return matches[0]


def memory_fields(cgroup):
    return {name: (cgroup / name).read_text().strip()
            for name in ('memory.max', 'memory.swap.max', 'memory.current',
                         'memory.peak', 'memory.events') if (cgroup / name).exists()}


def assert_boundary(parent):
    fields = memory_fields(parent)
    if fields.get('memory.max') != str(MEMORY_LIMIT) or fields.get('memory.swap.max') != '0':
        raise RuntimeError('The shared kernel cgroup must enforce 16 GiB and zero swap')
    return fields


def command(argv, check=True):
    result = subprocess.run(argv, text=True, capture_output=True, timeout=45)
    if check and result.returncode:
        raise RuntimeError(f'{argv[0]} failed ({result.returncode}): {result.stderr[-4000:]}')
    return result


def inspect(name):
    result = command(['podman', 'container', 'inspect', name], check=False)
    if result.returncode:
        return None
    return json.loads(result.stdout)[0]


def host_resources():
    fields = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key, value = line.split(':', 1)
        if key in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree'):
            fields[key + '_bytes'] = int(value.split()[0]) * 1024
    # Complete native area jobs before loading the teacher so host demand is
    # predictable even when synthesis uses a separate resource boundary.
    synthesis = command(['ps', '-C', 'verilog2plsav', '-o', 'pid=,rss=,comm='], check=False)
    fields['active_synthesis'] = [dict(pid=int(parts[0]), resident_bytes=int(parts[1]) * 1024,
                                       executable=parts[2])
                                  for line in synthesis.stdout.splitlines()
                                  if len(parts := line.split()) == 3]
    return fields


def status(name, parent):
    item = inspect(name)
    report = dict(container=name, timestamp_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                  exists=item is not None, owned=False, healthy=False)
    report['host_resources'] = host_resources()
    report['shared_parent_cgroup'] = str(parent)
    report['shared_parent_memory'] = assert_boundary(parent)
    if item is None:
        return report
    report.update(container_id=item['Id'], state=item['State'],
                  owned=item['Config'].get('Labels', {}).get('phy-engine.task') == OWNER,
                  host_config={key: item.get('HostConfig', {}).get(key)
                               for key in ('Memory', 'MemorySwap', 'PortBindings')})
    logs = command(['podman', 'logs', '--tail', '80', name], check=False)
    report['logs_tail'] = logs.stdout + logs.stderr
    pid = item['State'].get('Pid', 0)
    if pid:
        groups = Path(f'/proc/{pid}/cgroup').read_text().splitlines()
        unified = next((line.split(':', 2)[2] for line in groups if line.startswith('0::')), None)
        if unified is not None:
            cgroup = Path('/sys/fs/cgroup') / unified.lstrip('/')
            report['host_cgroup'] = str(cgroup)
            report['memory_cgroup'] = memory_fields(cgroup)
            report['resource_boundary_verified'] = (
                parent in cgroup.parents and
                report['memory_cgroup'].get('memory.max') == str(MEMORY_LIMIT) and
                report['memory_cgroup'].get('memory.swap.max') == '0')
    try:
        with urllib.request.urlopen('http://127.0.0.1:18000/v1/models', timeout=3) as response:
            models = json.load(response)
        report['api_models'] = models
        report['healthy'] = bool(item['State'].get('Running') and report['owned'] and
                                 report.get('resource_boundary_verified') and
                                 any(row['id'] == 'qwen38-27b' for row in models.get('data', [])))
    except (OSError, ValueError, urllib.error.URLError) as error:
        report['api_status'] = str(error)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'status', 'stop'))
    parser.add_argument('--spec', type=Path, default=Path(__file__).with_name('teacher-launch.json'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'linux':
        raise RuntimeError('Run this only on the authorized SSH Linux validation host')
    spec = json.loads(args.spec.read_text())
    argv = spec['argv'][:]
    name = option(argv, '--name')
    assert name.startswith('phy-engine-qwen-distill-teacher-')
    assert '--replace' not in argv and '--rm' not in argv
    assert option(argv, '--memory') == '16g'
    assert option(argv, '--memory-swap') == '16g'
    assert option(argv, '-p') == '127.0.0.1:18000:8000'
    parent = Path(spec['required_cgroup_parent'])
    assert parent.is_absolute() and parent.is_relative_to('/sys/fs/cgroup')
    assert option(argv, '--cgroup-parent') == parent.name
    before = status(name, parent)
    if args.action == 'start':
        if before['exists']:
            raise RuntimeError('The named container already exists; inspect its state before choosing a new launch name')
        if before['host_resources']['active_synthesis']:
            raise RuntimeError('Native synthesis is still active; read its existing result and finish it before loading the teacher')
        # Bind to the exact existing patched image; never pull a substitute.
        image = json.loads(command(['podman', 'image', 'inspect',
                                   'localhost/cat1-vllm:v1.5-sm70-patched']).stdout)[0]
        actual_id = image['Id'].removeprefix('sha256:')
        if actual_id != spec['image_id']:
            raise RuntimeError('The local patched image changed; update the reviewed launch record first')
        argv[argv.index('localhost/cat1-vllm:v1.5-sm70-patched')] = actual_id
        label_index = argv.index('--entrypoint')
        argv[label_index:label_index] = ['--label', 'phy-engine.task=' + OWNER]
        launched = command(argv).stdout.strip()
        report = status(name, parent)
        if not report.get('resource_boundary_verified'):
            command(['podman', 'stop', '--time', '10', name])
            raise RuntimeError('Teacher was stopped because its actual cgroup was not inside the shared 16 GiB boundary')
        report.update(launch_container_id=launched, executed_argv=argv,
                      readiness='Start only creates a service; actual generation remains to be verified.')
    elif args.action == 'stop':
        if not before['exists'] or not before['owned']:
            raise RuntimeError('Refusing to stop a container without this task ownership label')
        command(['podman', 'stop', '--time', '30', name])
        report = status(name, parent)
    else:
        report = before
    report.update(launch_spec_sha256=hashlib.sha256(args.spec.read_bytes()).hexdigest(),
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: report.get(key) for key in
                      ('container', 'exists', 'owned', 'healthy', 'host_cgroup')}))


if __name__ == '__main__':
    main()
