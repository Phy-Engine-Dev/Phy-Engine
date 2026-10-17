"""Check the actual Linux scope used for this example's CPU validation."""
from pathlib import Path


def require_shared16():
    mount = Path('/sys/fs/cgroup')
    record = Path('/proc/self/cgroup').read_text().strip()
    relative = next(line.split(':', 2)[2] for line in record.splitlines()
                    if line.startswith('0::'))
    marker = 'phyengine-chat-training16-20261014.slice'
    assert marker in relative, 'Run inside the shared 16 GiB training slice'
    leaf = mount / relative.lstrip('/')
    parent = mount / (relative.split(marker)[0].lstrip('/') + marker)
    certificate = {'cgroup': record, 'shared_parent': {}, 'leaf': {}}
    for name, location in [('shared_parent', parent), ('leaf', leaf)]:
        values = {field: (location / field).read_text().strip()
                  for field in ['memory.max', 'memory.swap.max',
                                'memory.swap.current', 'memory.events']}
        assert values['memory.max'] == str(16 * 1024**3)
        assert values['memory.swap.max'] == '0'
        assert values['memory.swap.current'] == '0'
        events = dict(line.split() for line in values['memory.events'].splitlines())
        assert events['oom'] == '0' and events['oom_kill'] == '0'
        values['path'] = str(location)
        certificate[name] = values
    return certificate
