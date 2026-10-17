#!/usr/bin/env python3
"""Check fixed resource sharing across unsigned operands reduced to zero bits."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--iverilog-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    fixture=args.fixture.resolve()
    graph=out/'zero_width_share.v'
    completed=subprocess.run([str(fixture),str(graph)],text=True,capture_output=True,timeout=120)
    (out/'share.log').write_text(completed.stdout+completed.stderr)
    assert completed.returncode==0,'zero-width sharing fixture failed; see share.log'
    assert 'ZERO_WIDTH_SHARE_FIXED operations=3' in completed.stdout
    tools=args.iverilog_root.resolve()
    testbench=Path(__file__).resolve().with_name('zero_width_share_tb.v')
    compiled=subprocess.run([str(tools/'bin/iverilog'),'-B',str(tools/'lib/x86_64-linux-gnu/ivl'),
        '-g2012','-s','tb','-o',str(out/'semantics.vvp'),str(graph),str(testbench)],
        text=True,capture_output=True,timeout=120)
    (out/'compile.log').write_text(compiled.stdout+compiled.stderr)
    assert compiled.returncode==0,'post-sharing Verilog compilation failed; see compile.log'
    simulated=subprocess.run([str(tools/'bin/vvp'),str(out/'semantics.vvp')],
        text=True,capture_output=True,timeout=120)
    (out/'semantics.log').write_text(simulated.stdout+simulated.stderr)
    assert simulated.returncode==0,'known-value semantic checks failed; see semantics.log'
    assert 'ZERO_WIDTH_SHARE_SEMANTICS_PASS checks=393216' in simulated.stdout
    receipt={'passed':True,'merged_operations':3,'exhaustive_semantic_checks':393216,
        'input_cases':131072,'scenarios':['unary unsigned empty A','binary unsigned empty A',
                                       'binary unsigned empty B'],
        'fixture_sha256':hashlib.sha256(fixture.read_bytes()).hexdigest(),
        'post_share_verilog_sha256':hashlib.sha256(graph.read_bytes()).hexdigest(),
        'cgroup':Path('/proc/self/cgroup').read_text().strip()}
    (out/'summary.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt,indent=2))


if __name__=='__main__':main()
