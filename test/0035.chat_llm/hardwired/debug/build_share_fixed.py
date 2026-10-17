#!/usr/bin/env python3
"""Build an isolated CLI with one corrected Yosys share object.

The accepted CLI, DLL and static libraries are read only. Compile and run this
on the Linux host inside its existing 64 GiB test cgroup.
"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


repo = Path.cwd()
base = repo/'build-embedded'
out = base/'share-zero-width-fixed'
out.mkdir(exist_ok=True)
compiler='/usr/bin/clang++-20'
cli_before=sha(base/'verilog2plsav')
dll_before=sha(base/'libphyengine.so')
source=repo/'third-parties/yosys/passes/opt/share.cc'
obj=out/'share.cc.o'
subprocess.run([compiler,'-D_YOSYS_',f'-I{repo}/third-parties/yosys',f'-I{base}/embedded-yosys',
                '-O3','-g','-std=gnu++20','-fPIC','-Wall','-Wextra','-o',str(obj),'-c',str(source)],check=True)
archive=out/'libyosys.a'
shutil.copyfile(base/'embedded-yosys/libyosys.a',archive)
subprocess.run(['/usr/bin/ar','r',str(archive),str(obj)],check=True)
cli=out/'verilog2plsav'
objects=[base/'CMakeFiles/verilog2plsav.dir'/name for name in
         ['verilog2plsav.cpp.o','embedded_yosys.cpp.o','yosys_netlist.cpp.o','physicslab_extract.cpp.o']]
subprocess.run([compiler,'-O3','-DNDEBUG',*[str(x) for x in objects],'-o',str(cli),
                '-Xlinker','--push-state','-Xlinker','--whole-archive',str(archive),
                '-Xlinker','--pop-state',str(base/'embedded-yosys/libyosys-abc.a'),
                str(base/'embedded-yosys/_deps/fmt-build/libfmt.a'),'-ldl'],check=True)
assert sha(base/'verilog2plsav')==cli_before
assert sha(base/'libphyengine.so')==dll_before
receipt={'passed':True,'accepted_cli_unchanged':cli_before,'accepted_dll_unchanged':dll_before,
         'fixed_cli_sha256':sha(cli),'fixed_share_source_sha256':sha(source),
         'fixed_cli':str(cli),'cgroup':Path('/proc/self/cgroup').read_text().strip()}
(out/'build-summary.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps(receipt,indent=2))
