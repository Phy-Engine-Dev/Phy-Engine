#!/usr/bin/env python3
"""Independent exact-integer and clock-edge proof of fused fixed-CSD outputs.

Reuse the frozen generic micro arithmetic/protocol fixtures, adding a separate
real-clock observer for INIT, every signed microterm, and final-term argmax.
Run only inside the SSH Linux 16 GiB no-swap test container.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import random
import re
import subprocess
import time

import verify_hardwired as reference


def monitor(weights, core, residual):
    hidden = weights['hidden']
    groups = reference.micro_groups(weights, residual)
    acc_bits = int(re.search(r'ACC_BITS\s*=\s*(\d+)', core).group(1))
    fraction = weights['weight_fraction_bits']
    visible = list(range(27)) + [reference.EOS]
    lines = []
    for name, mode in (('input', 0), ('output', 2)):
        rows = groups[mode]
        count_cases = '\n'.join(f'            {row}: {name}_terms={max(1,len(terms))};'
                                for row, terms in rows.items())
        operand_cases, negative_cases = [], []
        for row, terms in rows.items():
            operand_cases.append(f'            {row}: begin case(phase)')
            negative_cases.append(f'            {row}: begin case(phase)')
            for phase, (source, sign, shift) in enumerate(terms):
                operand_cases.append(f'                {phase}: {name}_operand=$signed(dut.hidden[{source}])*{1<<shift};')
                negative_cases.append(f'                {phase}: {name}_negative={int(sign<0)};')
            operand_cases.append('                default:begin end endcase end')
            negative_cases.append('                default:begin end endcase end')
        prefix_cases = []
        for row, terms in rows.items():
            prefix_cases.append(f'            {row}: begin')
            if mode == 2:
                prefix_cases.append(f'                {name}_prefix={64*weights["bo"][row]};')
            elif residual:
                prefix_cases.append(f'                {name}_prefix={name}_prefix+$signed(dut.hidden[{row}])*{1<<fraction};')
            for phase, (source, sign, shift) in enumerate(terms):
                prefix_cases.append(f'                if(completed>{phase}) {name}_prefix={name}_prefix+({sign*(1<<shift)})*$signed(dut.hidden[{source}]);')
            prefix_cases.append('            end')
        initial = f'{name}_embedding(dut.token,row)' if mode == 0 else '0'
        lines.append(f'''
    function automatic integer {name}_terms(input integer row);
        begin {name}_terms=1;case(row)
{count_cases}
            default:begin end endcase end
    endfunction
    function automatic signed [31:0] {name}_operand(input integer row,input integer phase);
        begin {name}_operand=0;case(row)
{chr(10).join(operand_cases)}
            default:begin end endcase end
    endfunction
    function automatic integer {name}_negative(input integer row,input integer phase);
        begin {name}_negative=0;case(row)
{chr(10).join(negative_cases)}
            default:begin end endcase end
    endfunction
    function automatic signed [31:0] {name}_prefix(input integer row,input integer completed);
        begin {name}_prefix={initial};case(row)
{chr(10).join(prefix_cases)}
            default:begin end endcase end
    endfunction
''')
    embedding_cases=[]
    for token in range(30):
        embedding_cases.append(f'            {token}: begin case(row)')
        for row in range(hidden):
            embedding_cases.append(f'                {row}: input_embedding={64*(weights["wx"][token][row]+weights["bh"][row])};')
        embedding_cases.append('                default:begin end endcase end')
    lines.insert(0, f'''
    integer micro_fused_input_terms=0,micro_fused_input_rows=0;
    integer micro_fused_output_terms=0,micro_fused_output_rows=0,micro_fused_outputs=0,micro_fused_ties=0;
    integer in_row=0,in_phase=0,in_base,in_prefix,in_final,in_operand,in_negative;
    reg in_active=0;
    integer out_row=0,out_phase=0,out_score=0,out_token=0;
    integer out_base,out_prefix,out_final,out_operand,out_negative,out_better,out_emitted,out_complete_rows=0;
    reg out_active=0;
    function automatic signed [31:0] input_embedding(input integer token,input integer row);
        begin input_embedding=0;case(token)
{chr(10).join(embedding_cases)}
            default:begin end endcase end
    endfunction
''')
    init_checks = f'''
                if($signed(dut.adder_a) !== input_embedding(dut.token,in_row) || dut.subtract_term !== 0 ||
                   $signed(dut.operand) !== $signed(dut.hidden[in_row])*{1<<fraction} ||
                   $signed(dut.accumulated) !== in_base)
                    $fatal(1,"folded INIT carry selection/result row=%0d",in_row);
''' if residual else ''
    lines.append(f'''
    // This observer runs only for real clock edges. Arithmetic fixture calls
    // pause the clock; their hierarchy writes cannot manufacture a PASS here.
    always @(posedge clk or negedge rst_n) begin
        if(clock_enabled && rst_n && !clear)begin
            if(dut.state==dut.INIT)begin
                if(!in_active)begin in_active=1;in_row=0;in_phase=0;end
                if(dut.neuron !== in_row) $fatal(1,"micro INIT neuron sequence");
                in_base=input_prefix(in_row,0);
{init_checks}
                #1;
                if(dut.state !== dut.MAC || dut.term_index !== 0 || $signed(dut.accumulator) !== in_base)
                    $fatal(1,"micro INIT embedding/residual initialization");
            end else if(dut.state==dut.MAC)begin
                if(!in_active || dut.neuron !== in_row || dut.term_index !== in_phase)
                    $fatal(1,"micro input row/term order");
                in_base=input_prefix(in_row,in_phase);in_prefix=input_prefix(in_row,in_phase+1);
                in_operand=input_operand(in_row,in_phase);in_negative=input_negative(in_row,in_phase);
                in_final=in_phase==input_terms(in_row)-1;
                if($signed(dut.operand) !== in_operand || dut.subtract_term !== (in_negative!=0) || dut.last_term !== (in_final!=0))
                    $fatal(1,"micro input operand/sign/deadline");
                if($signed(dut.adder_a) !== in_base || $signed(dut.accumulated) !== in_prefix)
                    $fatal(1,"micro input full-width signed prefix");
                micro_fused_input_terms=micro_fused_input_terms+1;
                #1;
                if($signed(dut.accumulator) !== in_prefix) $fatal(1,"micro input registered prefix");
                if(in_final)begin
                    if(dut.state !== dut.ACT) $fatal(1,"micro input final-term state");
                    micro_fused_input_rows=micro_fused_input_rows+1;
                    in_row=in_row+1;in_phase=0;if(in_row==H)in_active=0;
                end else begin
                    in_phase=in_phase+1;
                    if(dut.state !== dut.MAC || dut.term_index !== in_phase) $fatal(1,"micro input next term");
                end
            end else if(dut.state!=dut.ACT)in_active=0;
        end else in_active=0;
    end
    always @(posedge clk or negedge rst_n)begin
        if(clock_enabled && rst_n && !clear)begin
            if(dut.state==dut.OUT_BIAS || dut.state==dut.OUT_CHECK)
                $fatal(1,"fused micro entered obsolete output state");
            if(dut.state==dut.OUT_MAC)begin
                if(!out_active)begin
                    out_active=1;out_row=0;out_phase=0;out_score={-(1<<(acc_bits-1))};out_token=0;out_complete_rows=0;
                end
                if(dut.logit_token !== out_row || dut.term_index !== out_phase || out_row==27 || out_row==29)
                    $fatal(1,"fused micro logit/term sequence");
                out_base=output_prefix(out_row,out_phase);out_prefix=output_prefix(out_row,out_phase+1);
                out_operand=output_operand(out_row,out_phase);out_negative=output_negative(out_row,out_phase);
                out_final=out_phase==output_terms(out_row)-1;
                if($signed(dut.operand) !== out_operand || dut.subtract_term !== (out_negative!=0) || dut.last_term !== (out_final!=0))
                    $fatal(1,"fused output operand/sign/final term");
                if($signed(dut.adder_a) !== out_base || $signed(dut.accumulated) !== out_prefix)
                    $fatal(1,"fused output signed bias/prefix row=%0d term=%0d expected=%0d actual=%0d",out_row,out_phase,out_prefix,$signed(dut.accumulated));
                if(out_final)begin
                    out_better=(out_row==0 || out_prefix>out_score);
                    if(dut.better !== (out_better!=0)) $fatal(1,"fused micro strict argmax");
                    if(out_row!=0 && out_prefix==out_score)micro_fused_ties=micro_fused_ties+1;
                    if(out_better)begin out_score=out_prefix;out_token=out_row;end
                    out_emitted=(dut.reply_count>=63)?28:out_token;
                    micro_fused_output_rows=micro_fused_output_rows+1;
                    out_complete_rows=out_complete_rows+1;
                end
                micro_fused_output_terms=micro_fused_output_terms+1;
                #1;
                if($signed(dut.accumulator) !== out_prefix || $signed(dut.best_score) !== out_score || dut.best_token !== out_token)
                    $fatal(1,"fused micro registered prefix/best");
                if(out_final && out_row==28)begin
                    if(out_complete_rows!=28) $fatal(1,"fused micro did not evaluate exactly 28 visible logits");
                    if(dut.state !== dut.WAIT_OUT || output_valid !== 1 || output_token !== out_emitted)
                        $fatal(1,"fused micro final operand missing from emitted argmax");
                    micro_fused_outputs=micro_fused_outputs+1;out_active=0;
                end else begin
                    if(dut.state !== dut.OUT_MAC || output_valid !== 0) $fatal(1,"premature fused micro output");
                    if(out_final)begin out_row=(out_row==26)?28:out_row+1;out_phase=0;end
                    else out_phase=out_phase+1;
                    if(dut.logit_token !== out_row || dut.term_index !== out_phase) $fatal(1,"fused micro next logit/term");
                end
            end else out_active=0;
        end else out_active=0;
    end
''')
    return '\n'.join(lines), groups


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights',required=True,type=Path)
    parser.add_argument('--core',required=True,type=Path)
    parser.add_argument('--iverilog-root',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--residual-init-folded',action='store_true')
    parser.add_argument('--factor-embedding',action='store_true')
    parser.add_argument('--random-vectors',type=int,default=160)
    parser.add_argument('--random-prompts',type=int,default=48)
    parser.add_argument('--timeout',type=int,default=600)
    args=parser.parse_args()
    limits={'memory_max':int(Path('/sys/fs/cgroup/memory.max').read_text()),
            'memory_swap_max':int(Path('/sys/fs/cgroup/memory.swap.max').read_text()),
            'cgroup':Path('/proc/self/cgroup').read_text().strip()}
    assert limits['memory_max']==16*1024**3 and limits['memory_swap_max']==0, limits
    weights_path,core_path=args.weights.resolve(),args.core.resolve()
    weights=json.loads(weights_path.read_text());core=core_path.read_text()
    assert weights.get('decoder')!='conditional_previous_character_and_reply_position'
    hidden=reference.validate_weights(weights,True)
    if args.residual_init_folded:
        assert weights.get('fixed_residual_diagonal')==1<<weights['weight_fraction_bits']
        assert all(weights['wh'][i][i]==weights['fixed_residual_diagonal'] for i in range(hidden))
    protected=[weights_path,core_path,Path(__file__).resolve(),Path(reference.__file__).resolve()]
    before={str(path):reference.digest(path) for path in protected}
    bounds=reference.micro_bounds(weights,core,args.residual_init_folded)
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    rng=random.Random(0x351616)
    vectors=[[0]*hidden,[-64]*hidden,[63]*hidden,
             [63 if i%2 else -64 for i in range(hidden)],[-64 if i%2 else 63 for i in range(hidden)]]
    for index in range(hidden):
        for value in (-64,63):
            vector=[0]*hidden;vector[index]=value;vectors.append(vector)
    vectors.extend([[rng.randrange(-64,64) for _ in range(hidden)] for _ in range(args.random_vectors)])
    prompts=['hi','hello','bye','thanks','how are you','','a',' ','z','what is your name']
    prompts.extend(''.join(rng.choice(reference.ALPHABET) for _ in range(rng.randrange(1,20))) for _ in range(args.random_prompts))
    tb,arithmetic,generations=reference.make_tb(weights,vectors,prompts,output,
        ['recur_sum','context_sum','output_sum'],core,micro=True,
        residual_init_folded=args.residual_init_folded,factor_embedding=args.factor_embedding)
    observed,groups=monitor(weights,core,args.residual_init_folded)
    tb_source=tb.read_text()
    marker='    task wait_idle;'
    assert tb_source.count(marker)==1
    tb_source=tb_source.replace(marker,observed+'\n'+marker)
    prefix_marker='            if($signed(dut.accumulated) !== expected_sum)'
    micro_begin=tb_source.index('    task micro_case(')
    micro_end=tb_source.index('    endtask',micro_begin)
    micro_task=tb_source[micro_begin:micro_end]
    assert micro_task.count(prefix_marker)==1
    micro_task=micro_task.replace(prefix_marker,
        '            if($signed(dut.adder_a) !== prefix) $fatal(1,"micro arithmetic carry input prefix/bias");\n'+prefix_marker)
    tb_source=tb_source[:micro_begin]+micro_task+tb_source[micro_end:]
    input_compute=sum(2+max(1,len(terms)) for terms in groups[0].values())+1
    output_compute=sum(max(1,len(terms)) for terms in groups[2].values())
    offsets=(0,1,2,hidden-1,hidden,input_compute-1,input_compute,output_compute,output_compute+1,output_compute+8)
    old_aborts=re.findall(r'        abort_case\(\d+, [01], [^;]+\);',tb_source)
    assert len(old_aborts)==20
    bos,_=reference.step(weights,[0]*hidden,reference.BOS)
    for old,offset,asynchronous in zip(old_aborts,[v for v in offsets for _ in (0,1)],[v for _ in offsets for v in (0,1)]):
        tb_source=tb_source.replace(old,f'        abort_case({offset}, {asynchronous}, {reference.packed(bos)});',1)
    input_abort_task='''
    task abort_input_case(input integer offset,input integer asynchronous,input [H*7-1:0] bos_context);
        begin
            restart(0,bos_context);wait_idle;
            @(negedge clk);input_valid=1;input_token=0;
            @(negedge clk);input_valid=0;
            repeat(offset)@(negedge clk);
            restart(asynchronous,bos_context);aborts=aborts+1;
        end
    endtask
'''
    tb_source=tb_source.replace(marker,input_abort_task+'\n'+marker)
    pass_marker='        $display("PASS hardwired independent_integer'
    assert tb_source.count(pass_marker)==1
    input_abort_calls='\n'.join(f'        abort_input_case({offset}, {asynchronous}, {reference.packed(bos)});'
        for offset in (0,1,hidden,input_compute-2,input_compute-1,input_compute,input_compute+1) for asynchronous in (0,1))
    tb_source=tb_source.replace(pass_marker,input_abort_calls+'\n'+pass_marker)
    finish='        $finish;'
    assert tb_source.count(finish)==1
    tb_source=tb_source.replace(finish,
        '        $display("MICRO_FUSED_METRICS micro_fused_input_terms=%0d micro_fused_input_rows=%0d micro_fused_output_terms=%0d micro_fused_output_rows=%0d micro_fused_outputs=%0d micro_fused_ties=%0d",micro_fused_input_terms,micro_fused_input_rows,micro_fused_output_terms,micro_fused_output_rows,micro_fused_outputs,micro_fused_ties);\n'+finish)
    tb.write_text(tb_source)
    tools=args.iverilog_root.resolve()
    library=next((path for path in (tools/'lib/x86_64-linux-gnu/ivl',tools/'lib/ivl') if path.is_dir()),None)
    assert library is not None,'Icarus library missing'
    executable=output/'hardwired.vvp'
    command=[str(tools/'bin/iverilog'),'-B',str(library),'-g2012','-s','chat_hardwired_tb','-o',str(executable),str(core_path),str(tb)]
    started=time.monotonic()
    compiled=subprocess.run(command,text=True,capture_output=True,timeout=args.timeout)
    (output/'compile.log').write_text(compiled.stdout+compiled.stderr)
    if compiled.returncode:raise RuntimeError(compiled.stderr)
    completed=subprocess.run([str(tools/'bin/vvp'),str(executable)],text=True,capture_output=True,timeout=args.timeout)
    log=completed.stdout+completed.stderr;(output/'rtl.log').write_text(log)
    if completed.returncode or 'PASS hardwired independent_integer' not in log:raise RuntimeError(log[-10000:])
    after={str(path):reference.digest(path) for path in protected}
    assert before==after,'Proof input/source changed'
    counts={name:int(value) for name,value in re.findall(r'(\w+)=(\d+)',log.split('PASS hardwired independent_integer')[-1])}
    timing=[]
    for line in log.splitlines():
        if line.startswith('OUTPUT_CYCLES '):
            sample,position,token,first,interval,stall=map(int,line.split()[1:])
            timing.append(dict(sample=sample,position=position,token=token,generate_to_valid_cycles=first,
                               previous_accept_to_valid_cycles=interval,backpressure_cycles=stall))
    encoder=[int(value) for value in re.findall(r'ENCODER_CYCLES (\d+)',log)]
    assert encoder and all(value==input_compute+1 for value in encoder)
    assert timing and all(row['generate_to_valid_cycles']==output_compute+1 for row in timing if row['position']==0)
    assert all(row['previous_accept_to_valid_cycles']==input_compute+output_compute for row in timing if row['position']>0)
    assert counts['micro_fused_output_rows']>=28*counts['micro_fused_outputs']
    assert counts['micro_fused_input_rows'] and counts['micro_fused_output_terms']
    report=dict(passed=True,independent_specification='Direct integer tensor dots and independently derived signed-power terms; true clock-edge prefixes and strict final-term argmax',
                hidden=hidden,weight_bits=weights['weight_bits'],weight_fraction_bits=weights['weight_fraction_bits'],hidden_scale=64,
                serial_csd_microterms=True,fused_output=True,residual_initializer_folded=args.residual_init_folded,
                factored_embedding=args.factor_embedding,vectors=len(vectors),arithmetic_coverage=arithmetic,arithmetic_bounds=bounds,
                encoder_token_coverage=list(range(30)),decoder_previous_token_coverage=list(range(30)),decoder_position_coverage=list(range(64)),
                counts=counts,generation_samples=generations,timing=timing,encoder_cycle_observations=encoder,
                forced_deadline_generations=sum(row['forced_eos'] for row in generations),maximum_visible_tokens_checked=max(len(row['tokens'])-1 for row in generations),
                independent_expected_schedule=dict(input_compute_cycles=input_compute,input_token_cycles=input_compute+1,
                    first_output_valid_cycles=output_compute+1,subsequent_output_token_interval_cycles=input_compute+output_compute+1,
                    input_microterms_by_row={row:max(1,len(terms)) for row,terms in groups[0].items()},
                    output_microterms_by_row={row:max(1,len(terms)) for row,terms in groups[2].items()}),
                sources_sha256=after,testbench_sha256=reference.digest(tb),rtl_log_sha256=reference.digest(output/'rtl.log'),
                seconds=round(time.monotonic()-started,3),**limits)
    (output/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True,counts=counts,independent_expected_schedule=report['independent_expected_schedule']),indent=2))


if __name__=='__main__':main()
