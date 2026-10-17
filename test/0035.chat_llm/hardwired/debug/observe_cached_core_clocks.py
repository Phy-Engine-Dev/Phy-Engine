#!/usr/bin/env python3
"""Observe cached-core interface clocks without changing its source or seal."""
import argparse,hashlib,importlib.util,json,re,subprocess,time
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def extra_fixtures(weights, reference):
    context=[0]*weights['hidden']
    for token in (29,7,8,27):context,_=reference.step(weights,context,token)
    def reply(vector):
        previous=27;tokens=[]
        for position in range(64):
            state,_=reference.step(weights,vector,previous,position)
            scores=reference.scores(weights,state)
            visible=list(range(27))+[28]
            best=max(visible,key=lambda token:scores[token])
            token=28 if position==63 else best
            tokens.append(token)
            if token==28:break
            previous=token
        assert tokens[-1]==28
        return tokens
    original=reply(context)
    appended,_=reference.step(weights,context,0)
    new_input=reply(appended)
    def accepts(tokens):return '\n'.join(f"        expect_token(5'd{token});" for token in tokens)+'\n        finish_generation;'
    lines=['''        // Existing prompt context must survive decoder outputs and EOS.
        clear_model;feed(5'd7);feed(5'd8);feed(5'd27);begin_generation;''',accepts(original),
        '        begin_generation;',accepts(original),
        '        $display("CACHE_CASE warm_repeat sample=%0d",sample);',
        '''        // Accepted input after EOS invalidates the cache and updates the
        // original prompt context, rather than the last Q6 decoder outputs.
        feed(5'd0);
        if(dut.context_cached!==0)$fatal(1,"accepted new input did not invalidate cache");
        begin_generation;''',accepts(new_input),
        '        $display("CACHE_CASE new_input sample=%0d",sample);']
    for row,asynchronous in ((0,False),(4,False),(8,True)):
        lines += ['''        clear_model;
        for(cache_row=0;cache_row<16;cache_row=cache_row+1) dut.context_cache[cache_row]='x;
        feed(5'd7);feed(5'd8);feed(5'd27);begin_generation;''',
        f"        while(dut.state!==dut.PROJECT || dut.neuron!==4'd{row}) @(negedge clk);",
        '        if(dut.context_cached!==0)$fatal(1,"partial cache exposed as valid");']
        if asynchronous:
            lines += ['''        #2;rst_n=0;#1;
        if(dut.context_cached!==0 || output_valid!==0 || input_ready!==0)$fatal(1,"partial projection async reset");
        #1;rst_n=1;
        while(!input_ready) @(negedge clk);''']
        else:lines+=['        clear_model;']
        lines+=['        feed(5\'d7);feed(5\'d8);feed(5\'d27);begin_generation;',accepts(original),
            f'        $display("CACHE_CASE partial_rollback_{row}_{int(asynchronous)} sample=%0d",sample);']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--iverilog-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    base,root,out=(p.resolve() for p in (args.source,args.iverilog_root,args.output))
    assert not out.exists()
    out.mkdir(parents=True)
    reference_path=Path(__file__).resolve().parents[1]/'verification/verify_hardwired.py'
    spec=importlib.util.spec_from_file_location('frozen_independent_integer_reference',reference_path)
    reference=importlib.util.module_from_spec(spec);spec.loader.exec_module(reference)
    weights=json.loads((base/'model/weights.json').read_text())
    paths=[base/'chat_lm.v',base/'model/weights.v',base/'model/weights.json',base/'model/test_vectors.vh',base/'chat_lm_tb.v',Path(__file__).resolve(),reference_path]
    before={str(p):sha(p) for p in paths}
    tb=(base/'chat_lm_tb.v').read_text()
    replacements={
     'integer cycles=0, checked=0, waits;':'integer cycles=0, checked=0, waits;\n    integer feed_cycle,start_cycle,valid_cycle,previous_accept,accepted_cycle,sample=-1,position,cache_row;',
     'input_token=value; input_valid=1;':'feed_cycle=cycles; input_token=value; input_valid=1;',
     '            while (!input_ready) @(negedge clk);\n        end\n    endtask\n    task begin_generation;':'            while (!input_ready) @(negedge clk);\n            $display("ENCODER_CYCLES %0d",cycles-feed_cycle);\n        end\n    endtask\n    task begin_generation;',
     '            start_generate=1;':'            sample=sample+1;position=0;start_cycle=cycles;previous_accept=-1;start_generate=1;',
     '            if (output_token !== expected)':'            valid_cycle=cycles;\n            if (output_token !== expected)',
     '            checked=checked+1;':'            accepted_cycle=cycles;\n            $display("OUTPUT_CYCLES %0d %0d %0d %0d %0d %0d",sample,position,expected,valid_cycle-start_cycle,previous_accept<0?-1:valid_cycle-previous_accept,7+(checked%13));\n            previous_accept=accepted_cycle;position=position+1;checked=checked+1;'}
    for old,new in replacements.items():
        assert tb.count(old)==1,old
        tb=tb.replace(old,new)
    marker='        `include "model/test_vectors.vh"\n'
    assert tb.count(marker)==1
    tb=tb.replace(marker,marker+extra_fixtures(weights,reference))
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
    assert len(set(encoder))==len(set(following))==1
    assert set(first)=={following[0],following[0]+144},'Cold and warm start must differ by the full exact projection'
    cache_cases={name:int(sample) for name,sample in re.findall(r'CACHE_CASE (\S+) sample=(\d+)',done.stdout)}
    assert cache_cases.keys()=={'warm_repeat','new_input','partial_rollback_0_0','partial_rollback_4_0','partial_rollback_8_1'}
    for name,sample in cache_cases.items():
        observed=next(t['generate_to_valid_cycles'] for t in timing if t['sample']==sample and t['position']==0)
        assert observed==following[0]+(0 if name=='warm_repeat' else 144),(name,observed)
    assert before=={str(p):sha(p) for p in paths}
    report={'passed':True,'scope':'Actual interface clock observation on existing model fixtures only; independent arithmetic/protocol acceptance seal is separate',
        'encoder_cycle_observations':encoder,
        'timing':[row for row in timing if row['sample']!=cache_cases['warm_repeat']],
        'all_timing_observations_including_warm_reuse':timing,
        'first_output_valid_cycles':max(first),'warm_context_first_output_valid_cycles':min(first),
        'output_token_interval_cycles':following[0],
        'cold_context_projection_startup_cycles':144,
        'cold_cache_poison_and_partial_abort_cases':cache_cases,
        'sources_sha256':before,'observer_testbench_sha256':sha(path),'rtl_log_sha256':sha(out/'rtl.log'),
        'seconds':round(time.monotonic()-started,3)}
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('passed','scope','first_output_valid_cycles','output_token_interval_cycles')},indent=2))


if __name__=='__main__':main()
