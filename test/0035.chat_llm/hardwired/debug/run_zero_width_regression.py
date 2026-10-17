#!/usr/bin/env python3
"""Compare old and corrected embedded Yosys on all three empty-operand paths."""
import hashlib
import json
from pathlib import Path
import subprocess

repo=Path.cwd()
base=repo/'build-embedded'
out=base/'share-zero-width-fixed'
source=repo/'test/embedded_yosys/zero_width_share.cpp'
iverilog=repo/'task-tools/iverilog/extracted/usr'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(archive,name):
    path=out/name
    subprocess.run(['/usr/bin/clang++-20','-D_YOSYS_','-DYOSYS_LINK_ABC',
        '-I'+str(repo/'third-parties/yosys'),'-I'+str(base/'embedded-yosys'),
        '-O2','-g','-std=gnu++20',str(source),'-o',str(path),
        '-Xlinker','--push-state','-Xlinker','--whole-archive',str(archive),
        '-Xlinker','--pop-state',str(base/'embedded-yosys/libyosys-abc.a'),
        str(base/'embedded-yosys/_deps/fmt-build/libfmt.a'),'-ldl'],check=True)
    return path


old=fixture(base/'embedded-yosys/libyosys.a','zero_width_share_original')
new=fixture(out/'libyosys.a','zero_width_share_fixed')
old_result=subprocess.run([str(old),str(out/'original-graph.v')],text=True,capture_output=True,timeout=60)
(out/'original-fixture.log').write_text(old_result.stdout+old_result.stderr)
assert old_result.returncode == -11,old_result
new_result=subprocess.run([str(new),str(out/'fixed-graph.v')],text=True,capture_output=True,timeout=60)
(out/'fixed-fixture.log').write_text(new_result.stdout+new_result.stderr)
assert new_result.returncode==0,new_result
subprocess.run([str(iverilog/'bin/iverilog'),'-B',str(iverilog/'lib/x86_64-linux-gnu/ivl'),
    '-g2012','-s','tb','-o',str(out/'semantics.vvp'),str(out/'fixed-graph.v'),
    str(repo/'test/embedded_yosys/zero_width_share_tb.v')],check=True)
rtl=subprocess.run([str(iverilog/'bin/vvp'),str(out/'semantics.vvp')],text=True,capture_output=True,timeout=60)
(out/'semantics.log').write_text(rtl.stdout+rtl.stderr)
assert rtl.returncode==0 and 'checks=393216' in rtl.stdout,rtl
receipt={'passed':True,'original_returncode':old_result.returncode,'fixed_returncode':new_result.returncode,
    'fixture_scenarios':['unsigned empty A in unary negation','unsigned empty A in binary addition',
                        'unsigned empty B in binary subtraction'],
    'merged_operations':3,'exhaustive_semantic_checks':393216,'input_cases':131072,
    'source_sha256':sha(source),'fixed_share_sha256':sha(repo/'third-parties/yosys/passes/opt/share.cc'),
    'accepted_cli_sha256':sha(base/'verilog2plsav'),'fixed_cli_sha256':sha(out/'verilog2plsav'),
    'cgroup':Path('/proc/self/cgroup').read_text().strip(),
    'root_cause':'make_supercell called vector.back() on an empty unsigned operand after wreduce',
    'fix':'append one known-zero bit for empty unsigned operand before converting it to signed; signed empty extension would use X'}
(out/'regression-summary.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps(receipt,indent=2))
