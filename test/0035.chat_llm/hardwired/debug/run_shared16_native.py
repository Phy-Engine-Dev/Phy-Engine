#!/usr/bin/env python3
"""Run a CPU-only native command inside the verified shared16/no-swap scope."""
import argparse,datetime,json,os,subprocess,sys,time
from pathlib import Path

LIMIT=16*1024**3
PARENT='phyengine-chat-training16-20261014.slice'


def snapshot(path):
    return {'path':str(path),**{name:(path/name).read_text().strip() for name in
        ('memory.max','memory.swap.max','memory.current','memory.peak','memory.events')}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receipt',type=Path,required=True)
    parser.add_argument('--timeout',type=int,default=900)
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args();command=args.command
    if command and command[0]=='--':command=command[1:]
    assert command
    receipt=args.receipt.resolve()
    assert not receipt.exists(),'Preserve every previous execution receipt'
    relative=next(line.split(':',2)[2] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
    scope=Path('/sys/fs/cgroup')/relative.lstrip('/')
    parent=next((p for p in scope.parents if p.name==PARENT),None)
    assert parent is not None,'Native command is outside the required shared parent'
    before={name:snapshot(path) for name,path in (('scope',scope),('aggregate_parent',parent))}
    for state in before.values():
        assert int(state['memory.max'])==LIMIT and state['memory.swap.max']=='0',state
    report={'started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'scope':'CPU native command only; training/GPU launch is forbidden in this wrapper',
        'command':command,'pid':os.getpid(),'limits_before':before,'passed':False}
    receipt.parent.mkdir(parents=True,exist_ok=True)
    started=time.monotonic()
    try:
        env=os.environ.copy();env['OMP_NUM_THREADS']='2';env['OPENBLAS_NUM_THREADS']='1'
        env['CUDA_VISIBLE_DEVICES']='';env['NVIDIA_VISIBLE_DEVICES']='void'
        done=subprocess.run(command,capture_output=True,text=True,timeout=args.timeout,env=env)
        receipt.with_suffix('.log').write_text(done.stdout+done.stderr)
        report.update(exit_code=done.returncode,seconds=round(time.monotonic()-started,3),passed=done.returncode==0)
        print(done.stdout+done.stderr,end='')
    except Exception as error:
        report['error']=str(error)
        raise
    finally:
        report['limits_after']={name:snapshot(path) for name,path in (('scope',scope),('aggregate_parent',parent))}
        receipt.write_text(json.dumps(report,indent=2)+'\n')
    sys.exit(report['exit_code'])


if __name__=='__main__':main()
