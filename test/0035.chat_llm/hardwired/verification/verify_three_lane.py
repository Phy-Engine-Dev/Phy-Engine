#!/usr/bin/env python3
"""Run the frozen independent lane proof with three lanes permitted.

Only the argparse allowlist changes in memory. All integer math, fixtures,
clock-edge observers and protocol tests execute from the frozen source.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

FROZEN_REFERENCE_SHA256='eab13aecadf25717c5624caf1dccd819ceeb97568f531ee1266558a543114a9d'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--lanes',type=int,required=True)
    args,_=parser.parse_known_args()
    assert args.lanes==3,'Use the ordinary frozen verifier for other lane counts'
    path=Path(__file__).resolve().with_name('verify_hardwired.py')
    assert sha(path)==FROZEN_REFERENCE_SHA256,'The reference script is no longer the pinned source'
    limits={'memory_max':int(Path('/sys/fs/cgroup/memory.max').read_text()),
            'memory_swap_max':int(Path('/sys/fs/cgroup/memory.swap.max').read_text())}
    assert limits['memory_max']==16*1024**3 and limits['memory_swap_max']==0,limits
    source=path.read_text()
    old='choices=(1,2,4,8)'
    assert source.count(old)==1,'The original argparse lane guard changed'
    executable_source=source.replace(old,'choices=(1,2,3,4,8)',1)
    namespace={'__name__':'__main__','__file__':str(Path(__file__).resolve())}
    exec(compile(executable_source,str(path),'exec'),namespace)
    assert sha(path)==FROZEN_REFERENCE_SHA256,'The original verifier changed during execution'
    summary_path=args.output.resolve()/'summary.json'
    summary=json.loads(summary_path.read_text())
    assert summary['passed'] and summary['fixed_edge_lanes']==3
    summary['unmodified_reference_script']={
        'path':str(path),'sha256':FROZEN_REFERENCE_SHA256,
        'in_memory_executed_source_sha256':hashlib.sha256(executable_source.encode()).hexdigest(),
        'only_transformation':"argparse choices=(1,2,4,8) -> choices=(1,2,3,4,8); math, fixtures and monitors unchanged"}
    summary.update(limits)
    summary_path.write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({'three_lane_wrapper_passed':True,'unmodified_reference_script':summary['unmodified_reference_script']}))


if __name__=='__main__':main()
