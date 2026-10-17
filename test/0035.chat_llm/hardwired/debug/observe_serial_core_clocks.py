#!/usr/bin/env python3
"""Observe interface clock edges in a copied existing model fixture harness.

This records actual RTL clock observations. It is not an independent signed
arithmetic/protocol acceptance seal. Production sources remain unchanged.
"""
import argparse,hashlib,json,re,subprocess,time
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--iverilog-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    base,root,out=(p.resolve() for p in (args.source,args.iverilog_root,args.output))
    assert not out.exists()
    out.mkdir(parents=True)
    paths=[base/'chat_lm.v',base/'model/weights.v',base/'model/weights.json',base/'model/test_vectors.vh',base/'chat_lm_tb.v',Path(__file__).resolve()]
    before={str(p):sha(p) for p in paths}
    tb=(base/'chat_lm_tb.v').read_text()
    replacements={
     'integer cycles=0, checked=0, waits;':'integer cycles=0, checked=0, waits;\n    integer feed_cycle,start_cycle,valid_cycle,previous_accept,accepted_cycle,sample=-1,position;',
     'input_token=value; input_valid=1;':'feed_cycle=cycles; input_token=value; input_valid=1;',
     '            while (!input_ready) @(negedge clk);\n        end\n    endtask\n    task begin_generation;':'            while (!input_ready) @(negedge clk);\n            $display("ENCODER_CYCLES %0d",cycles-feed_cycle);\n        end\n    endtask\n    task begin_generation;',
     '            start_generate=1;':'            sample=sample+1;position=0;start_cycle=cycles;previous_accept=-1;start_generate=1;',
     '            if (output_token !== expected)':'            valid_cycle=cycles;\n            if (output_token !== expected)',
     '            checked=checked+1;':'            accepted_cycle=cycles;\n            $display("OUTPUT_CYCLES %0d %0d %0d %0d %0d %0d",sample,position,expected,valid_cycle-start_cycle,previous_accept<0?-1:valid_cycle-previous_accept,7+(checked%13));\n            previous_accept=accepted_cycle;position=position+1;checked=checked+1;'}
    for old,new in replacements.items():
        assert tb.count(old)==1,old
        tb=tb.replace(old,new)
    path=out/'clock_observer_tb.v';path.write_text(tb)
    library=next(p for p in (root/'lib/x86_64-linux-gnu/ivl',root/'lib/ivl') if p.is_dir())
    exe=out/'clock_observer.vvp'
    command=[str(root/'bin/iverilog'),'-B',str(library),'-g2012','-s','chat_lm_tb','-I',str(base),'-o',str(exe),str(base/'model/weights.v'),str(base/'chat_lm.v'),str(path)]
    compiled=subprocess.run(command,capture_output=True,text=True,timeout=120)
    (out/'compile.log').write_text(compiled.stdout+compiled.stderr)
    assert compiled.returncode==0,compiled.stderr
    started=time.monotonic()
    done=subprocess.run([str(root/'bin/vvp'),str(exe)],cwd=base,capture_output=True,text=True,timeout=600)
    (out/'rtl.log').write_text(done.stdout+done.stderr)
    assert done.returncode==0 and 'PASS chat_lm' in done.stdout,done.stdout+done.stderr
    encoder=[int(x) for x in re.findall(r'ENCODER_CYCLES (\d+)',done.stdout)]
    timing=[]
    for line in done.stdout.splitlines():
        if line.startswith('OUTPUT_CYCLES '):
            sample,position,token,first,next_cycles,stall=map(int,line.split()[1:])
            timing.append(dict(sample=sample,position=position,token=token,generate_to_valid_cycles=first,previous_accept_to_valid_cycles=next_cycles,backpressure_cycles=stall))
    first=[t['generate_to_valid_cycles'] for t in timing if t['position']==0]
    following=[t['previous_accept_to_valid_cycles']+1 for t in timing if t['position']>0]
    assert encoder and first and following
    assert len(set(encoder))==len(set(first))==len(set(following))==1
    assert first[0]==following[0]
    assert before=={str(p):sha(p) for p in paths}
    report={'passed':True,'scope':'Actual interface clock observation on existing model fixtures only; independent arithmetic/protocol acceptance seal is separate',
        'encoder_cycle_observations':encoder,'timing':timing,
        'first_output_valid_cycles':first[0],'output_token_interval_cycles':following[0],
        'sources_sha256':before,'observer_testbench_sha256':sha(path),'rtl_log_sha256':sha(out/'rtl.log'),
        'seconds':round(time.monotonic()-started,3)}
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('passed','scope','first_output_valid_cycles','output_token_interval_cycles')},indent=2))


if __name__=='__main__':main()
