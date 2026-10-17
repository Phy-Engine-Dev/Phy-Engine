#!/usr/bin/env python3
"""Independent JSON/ROM/integer/clock-edge proof for the accepted serial model.

The production core and its ROM are read without modification. Forced cap/tie
cases override only testbench output weights; they are never shipped models.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import random
import re
import subprocess
import time
import verify_hardwired as ref


def flatten(w):
    h=w['hidden']
    return ([value for row in w['wx'] for value in row]
            +[w['wh'][source][dest] for dest in range(h) for source in range(h)]
            +w['bh']+[0 if token in (27,29) else w['wo'][source][token] for token in range(30) for source in range(h)]
            +[0 if token in (27,29) else value for token,value in enumerate(w['bo'])]
            +[w['wp'][bit][dest] for dest in range(h) for bit in range(6)]
            +[w['wc'][source][dest] for dest in range(h) for source in range(h)])


def bounds(w,bits):
    minimum,maximum=-(1<<(bits-1)),(1<<(bits-1))-1
    rows=[]
    h=w['hidden'];rounding=1<<(w['weight_fraction_bits']-1)
    for dest in range(h):
        for token in range(30):
            bias=64*(w['wx'][token][dest]+w['bh'][dest])
            assert minimum<=64*w['wx'][token][dest]<=maximum
            for name in ('wh','wc'):
                low=high=bias
                if name=='wc':
                    low+=64*sum(min(0,row[dest]) for row in w['wp'])
                    high+=64*sum(max(0,row[dest]) for row in w['wp'])
                assert minimum<=low<=high<=maximum
                for source in range(h):
                    coefficient=w[name][source][dest]
                    low+=min(-64*coefficient,63*coefficient)
                    high+=max(-64*coefficient,63*coefficient)
                    assert minimum<=low<=high<=maximum
                assert high+rounding<=maximum
                rows.append(dict(role=name,row=dest,token=token,minimum=low,maximum=high+rounding))
    for token in list(range(27))+[28]:
        low=high=64*w['bo'][token]
        for source in range(h):
            coefficient=w['wo'][source][token]
            low+=min(-64*coefficient,63*coefficient);high+=max(-64*coefficient,63*coefficient)
            assert minimum<=low<=high<=maximum
        rows.append(dict(role='wo',row=token,minimum=low,maximum=high))
    return dict(passed=True,accumulator_bits=bits,all_prefixes_proven=True,rows=rows)


def make_tb(w,out,fused_bias,vectors,prompts):
    h=w['hidden'];frac=w['weight_fraction_bits'];wb=w['weight_bits'];acc=wb+(h+7).bit_length()+6
    values=flatten(w);ab=(len(values)-1).bit_length();address_count=1<<ab
    wx=0;wh=30*h;bh=wh+h*h;wo=bh+h;bo=wo+30*h;wp=bo+30;wc=wp+6*h
    cases='\n'.join(f'        reference_words[{index}]={value};' for index,value in enumerate(values) if value)
    bos,_=ref.step(w,[0]*h,ref.BOS)
    body=['        math_begin;']
    body.extend(f'        rom_case({index},{values[index] if index<len(values) else 0});' for index in range(address_count))
    if fused_bias:
        body.extend(f'        output_bias_case({token},{w["bo"][token] if token<30 else 0});' for token in range(32))
    for coefficient in range(-(1<<(wb-1)),1<<(wb-1)):
        for value in range(-64,64):body.append(f'        product_case({coefficient},{value},0,{coefficient*value});')
    rng=random.Random(0x5E21A1)
    additions=[(a,c,v) for a in (-(1<<(acc-1)),-1,0,1,(1<<(acc-1))-1)
               for c in (-16,0,15) for v in (-64,0,63)]
    additions.extend((rng.randrange(-(1<<(acc-1)),1<<(acc-1)),rng.randrange(-16,16),rng.randrange(-64,64)) for _ in range(512))
    for initial,c,value in additions:
        expected=(initial+c*value)&((1<<acc)-1)
        if expected&(1<<(acc-1)):expected-=1<<acc
        body.append(f'        product_case({c},{value},{initial},{expected});')
    body.append('        math_end;')
    for vector in vectors:
        for token in range(30):
            expected,_=ref.step(w,vector,token)
            body.append(f'        arbitrary_encode({ref.packed(vector)},{token},{ref.packed(expected)});')
    for previous in range(30):
        for position in range(64):
            vector=[rng.randrange(-64,64) for _ in range(h)]
            decoder,_=ref.step(w,vector,previous,position)
            logits=ref.scores(w,decoder)
            token=28 if position==63 else max(list(range(27))+[28],key=lambda t:logits[t])
            body.append(f'        arbitrary_decode({ref.packed(vector)},{previous},{position},{ref.packed(decoder)},{token});')
    reports=[]
    for sample,prompt in enumerate(prompts):
        context,tokens,forced=ref.reply(w,prompt)
        body.append(f'        restart(0,{ref.packed(bos)});')
        vector=bos
        for token in [ref.ALPHABET.index(char) for char in prompt]+[ref.SEP]:
            vector,_=ref.step(w,vector,token)
            body.append(f'        encode({token},{ref.packed(vector)});')
        body.append('        begin_generation;')
        previous=ref.SEP
        for position,token in enumerate(tokens):
            decoder,_=ref.step(w,context,previous,position)
            body.append(f'        accept({token},{ref.packed(decoder)},{ref.packed(context)},{position},{sample});')
            previous=token
        body.append('        finish_generation;')
        reports.append(dict(prompt=prompt,tokens=tokens,forced_eos=forced))
    # These cover the actual original-weight decoder and both control caps.
    for kind in (1,2):
        for trial in range(3):
            body.append(f'        restart(0,{ref.packed(bos)}); cap_kind={kind}; enable_cap; begin_generation;')
            previous=ref.SEP
            for position in range(64):
                decoder,_=ref.step(w,bos,previous,position)
                body.append(f'        accept({28 if position==63 else 0},{ref.packed(decoder)},{ref.packed(bos)},{position},-1);')
                previous=0
            body.append('        finish_generation; disable_cap; cap_generations=cap_generations+1;')
    decode=h*(h+9)+1;output=28*(h+(0 if fused_bias else 1));first=decode+output+1
    for offset in (0,1,2,8,h-1,h,h+1,decode-2,decode-1,decode,decode+1,first-1,first,first+1):
        for asynchronous in (0,1):body.append(f'        abort_case({offset},{asynchronous},0,{ref.packed(bos)});')
    for offset in (0,1,2,h-1,h,h+1,h*(h+3)-1,h*(h+3)):
        for asynchronous in (0,1):body.append(f'        abort_case({offset},{asynchronous},1,{ref.packed(bos)});')
    bias_probe='''
    task output_bias_case(input integer token,input signed [31:0] expected);
        begin dut.logit_token=token;#1;
            if($signed(dut.output_bias_weight)!==expected || $signed(dut.output_bias)!==expected*64)
                $fatal(1,"fixed BO lookup token=%0d",token);
            bo_lookup_checks=bo_lookup_checks+1;
        end
    endtask
''' if fused_bias else ''
    bias_force='force dut.output_bias_weight=forced_bias;' if fused_bias else ''
    bias_release='release dut.output_bias_weight;' if fused_bias else ''
    tb=f'''`timescale 1ns/1ps
module serial_fused_tb;
    localparam H={h},ACC={acc},WB={wb},FRACTION={frac},FUSED_BIAS={int(fused_bias)};
    localparam WXBASE={wx},WHBASE={wh},BHBASE={bh},WOBASE={wo},BOBASE={bo},WPBASE={wp},WCBASE={wc};
    reg clk=0,clock_enabled=1,rst_n=0,clear=0,input_valid=0,start_generate=0,output_ready=0;
    reg [4:0] input_token=0;wire input_ready,output_valid,busy;wire [4:0] output_token;
    reg [{ab-1}:0] rom_address;wire signed [{wb-1}:0] rom_value;
    integer cycles=0,rom_checks=0,product_checks=0,bo_lookup_checks=0,hidden_checks=0;
    integer encoder_transactions=0,decoder_cases=0,token_checks=0,hold_checks=0,aborts=0,cap_generations=0;
    integer prefix_checks=0,output_rows=0,complete_outputs=0,tie_checks=0;
    integer cap_kind=0,j,waits,start_cycle,valid_cycle,previous_accept,accepted_cycle;
    integer row,index_before,state_before,expected_address,expected_weight,base,nextsum,final_index;
    integer best={-(1<<(acc-1))},besttok=0,logit=0,phase=0,rows_in_output=0,emitted;
    reg out_active=0;reg [H*7-1:0] previous_context;reg [4:0] held;
    chat_lm dut(.clk(clk),.rst_n(rst_n),.clear(clear),.input_valid(input_valid),.input_token(input_token),
        .input_ready(input_ready),.start_generate(start_generate),.output_ready(output_ready),.output_valid(output_valid),.output_token(output_token),.busy(busy));
    chat_lm_weights isolated_rom(.address(rom_address),.value(rom_value));
    reg signed [31:0] reference_words[0:{address_count-1}];
    integer reference_index;
    initial begin
        for(reference_index=0;reference_index<{address_count};reference_index=reference_index+1)reference_words[reference_index]=0;
{cases}
    end
    always #5 if(clock_enabled)clk=~clk;
    always @(posedge clk)begin cycles=cycles+1;if(cycles>12000000)$fatal(1,"serial timeout");end
    function automatic signed [31:0] coefficient(input integer address);
        begin coefficient=(address>=0 && address<{address_count})?reference_words[address]:0;end
    endfunction
    function automatic signed [31:0] position_prefix(input integer token,input integer row,input integer completed);
        integer bit_index;begin
            position_prefix=64*(coefficient(WXBASE+token*H+row)+coefficient(BHBASE+row));
            for(bit_index=0;bit_index<completed;bit_index=bit_index+1)
                if(dut.reply_count[bit_index])position_prefix=position_prefix+64*coefficient(WPBASE+row*6+bit_index);
        end
    endfunction
    function automatic signed [31:0] recurrent_prefix(input integer row,input integer completed);
        integer source;begin
            recurrent_prefix=position_prefix(dut.token,row,dut.autoregressive?6:0);
            for(source=0;source<completed;source=source+1)
                recurrent_prefix=recurrent_prefix+$signed(dut.hidden[source])*coefficient((dut.autoregressive?WCBASE:WHBASE)+row*H+source);
        end
    endfunction
    function automatic signed [31:0] output_prefix(input integer row,input integer completed);
        integer source;begin
            output_prefix=cap_kind?(cap_kind==1 && row==0?64:0):64*coefficient(BOBASE+row);
            if(!cap_kind)for(source=0;source<completed;source=source+1)
                output_prefix=output_prefix+$signed(dut.hidden_next[source])*coefficient(WOBASE+row*H+source);
        end
    endfunction
    function automatic signed [31:0] clipped(input signed [31:0] value);
        integer rounded;begin rounded=(value+{1<<(frac-1)})>>>FRACTION;
            clipped=rounded>63?63:(rounded< -64?-64:rounded);end
    endfunction
    wire signed [WB-1:0] forced_bias=(cap_kind==1 && dut.logit_token==0)?1:0;
    wire signed [WB-1:0] forced_weight=(dut.state==dut.OUT_MAC)?0:
        ((dut.state==dut.OUT_BIAS)?forced_bias:coefficient(dut.address));
    // No pipeline assumption is imported from the production generator.
    always @(posedge clk or negedge rst_n)begin
        if(!rst_n || clear)out_active=0;
        else if(clock_enabled)begin
            state_before=dut.state;row=dut.neuron;index_before=dut.index;
            expected_address=-1;
            case(state_before)
                dut.WX:expected_address=WXBASE+dut.token*H+row;
                dut.BH:expected_address=BHBASE+row;
                dut.POSITION:expected_address=WPBASE+row*6+index_before;
                dut.MAC:expected_address=(dut.autoregressive?WCBASE:WHBASE)+row*H+index_before;
                dut.OUT_BIAS:expected_address=BOBASE+dut.logit_token;
                dut.OUT_MAC:expected_address=WOBASE+dut.logit_token*H+index_before;
            endcase
            if(expected_address>=0)begin
                expected_weight=coefficient(expected_address);
                if(cap_kind && state_before==dut.OUT_MAC)expected_weight=0;
                if(cap_kind && state_before==dut.OUT_BIAS)expected_weight=(cap_kind==1 && dut.logit_token==0)?1:0;
                if(dut.address!==expected_address || $signed(dut.weight)!==expected_weight)
                    $fatal(1,"ROM orientation/address state=%0d expected=%0d actual=%0d",state_before,expected_address,dut.address);
                if($signed(dut.biased_weight)!==64*expected_weight)$fatal(1,"biased signed weight");
            end
            case(state_before)
                dut.WX:begin nextsum=64*expected_weight;#1;
                    if(dut.state!==dut.BH || $signed(dut.accumulator)!==nextsum)$fatal(1,"WX initialization");end
                dut.BH:begin base=64*coefficient(WXBASE+dut.token*H+row);nextsum=position_prefix(dut.token,row,0);
                    if($signed(dut.accumulator)!==base)$fatal(1,"BH incoming prefix");#1;
                    if(dut.index!==0 || $signed(dut.accumulator)!==nextsum || dut.state!==(dut.autoregressive?dut.POSITION:dut.MAC))$fatal(1,"BH next prefix/state");end
                dut.POSITION:begin base=position_prefix(dut.token,row,index_before);nextsum=position_prefix(dut.token,row,index_before+1);
                    if($signed(dut.accumulator)!==base)$fatal(1,"position incoming prefix");#1;
                    if($signed(dut.accumulator)!==nextsum || dut.state!==((index_before==5)?dut.MAC:dut.POSITION) || dut.index!==((index_before==5)?0:index_before+1))$fatal(1,"position bit/prefix/state");prefix_checks=prefix_checks+1;end
                dut.MAC:begin base=recurrent_prefix(row,index_before);nextsum=recurrent_prefix(row,index_before+1);
                    if($signed(dut.accumulator)!==base || $signed(dut.mac_hidden)!==$signed(dut.hidden[index_before]) || $signed(dut.product)!==$signed(dut.hidden[index_before])*expected_weight)$fatal(1,"recurrent signed product/prefix");#1;
                    if($signed(dut.accumulator)!==nextsum || dut.state!==((index_before==H-1)?dut.ACT:dut.MAC))$fatal(1,"recurrent next prefix/state");prefix_checks=prefix_checks+1;end
                dut.ACT:begin nextsum=clipped(recurrent_prefix(row,H));#1;
                    if($signed(dut.hidden_next[row])!==nextsum)$fatal(1,"round/clip/store");end
                dut.COMMIT:begin for(j=0;j<H;j=j+1)previous_context[j*7+:7]=dut.hidden[j];#1;
                    for(j=0;j<H;j=j+1)if(dut.hidden[j]!== (dut.autoregressive?previous_context[j*7+:7]:dut.hidden_next[j]))$fatal(1,"conditional frozen context/encoder commit");end
                dut.OUT_CHECK:$fatal(1,"obsolete OUT_CHECK entered");
                dut.OUT_BIAS:begin
                    if(FUSED_BIAS)$fatal(1,"obsolete fused OUT_BIAS entered");
                    if(!out_active)begin out_active=1;logit=0;phase=0;best={-(1<<(acc-1))};besttok=0;rows_in_output=0;end
                    if(dut.logit_token!==logit)$fatal(1,"bias logit sequence");nextsum=output_prefix(logit,0);#1;
                    if(dut.state!==dut.OUT_MAC || dut.index!==0 || $signed(dut.accumulator)!==nextsum)$fatal(1,"output bias initialization");end
                dut.OUT_MAC:begin
                    if(!out_active)begin
                        if(!FUSED_BIAS)$fatal(1,"missing original bias phase");
                        out_active=1;logit=0;phase=0;best={-(1<<(acc-1))};besttok=0;rows_in_output=0;
                    end
                    if(dut.logit_token!==logit || index_before!==phase || logit==27 || logit==29)$fatal(1,"output row/index/control token");
                    base=output_prefix(logit,phase);nextsum=output_prefix(logit,phase+1);final_index=(phase==H-1);
                    if(!(FUSED_BIAS && phase==0) && $signed(dut.accumulator)!==base)$fatal(1,"output incoming full prefix");
                    if($signed(dut.mac_hidden)!==$signed(dut.hidden_next[phase]) || $signed(dut.product)!==$signed(dut.hidden_next[phase])*expected_weight || $signed(dut.completed_accumulator)!==nextsum)$fatal(1,"completed sum/final signed product");
                    if(final_index)begin
                        if(dut.better!==((logit==0 || nextsum>best)?1:0))$fatal(1,"strict final argmax");
                        if(logit!=0 && nextsum==best)tie_checks=tie_checks+1;
                        if(logit==0 || nextsum>best)begin best=nextsum;besttok=logit;end
                        rows_in_output=rows_in_output+1;output_rows=output_rows+1;
                        emitted=(dut.reply_count>=63)?28:besttok;
                    end
                    prefix_checks=prefix_checks+1;#1;
                    if($signed(dut.accumulator)!==nextsum || $signed(dut.best_score)!==best || dut.best_token!==besttok)$fatal(1,"registered sum/best dropped final product");
                    if(final_index && logit==28)begin
                        if(rows_in_output!=28 || dut.state!==dut.WAIT_OUT || output_valid!==1 || output_token!==emitted)$fatal(1,"final argmax/EOS emission");
                        complete_outputs=complete_outputs+1;out_active=0;
                    end else if(final_index)begin
                        logit=(logit==26)?28:logit+1;phase=0;
                        if(output_valid!==0 || dut.logit_token!==logit || dut.state!==(FUSED_BIAS?dut.OUT_MAC:dut.OUT_BIAS) || (FUSED_BIAS && dut.index!==0))$fatal(1,"next visible output row");
                    end else begin phase=phase+1;if(dut.state!==dut.OUT_MAC || dut.index!==phase || output_valid!==0)$fatal(1,"output next product");end
                end
            endcase
        end
    end
    task idle;begin waits=0;while(!input_ready)begin @(negedge clk);waits=waits+1;if(waits>20000)$fatal(1,"idle timeout");end
        if(output_valid || busy)$fatal(1,"idle handshake");end endtask
    task wait_output;begin waits=0;while(!output_valid)begin @(negedge clk);waits=waits+1;if(waits>20000)$fatal(1,"output timeout");end
        if(input_ready || !busy || output_token>28 || output_token==27)$fatal(1,"output handshake/control token");end endtask
    task hidden_case(input [H*7-1:0] expected,input integer scratch);begin
        for(j=0;j<H;j=j+1)begin if((scratch?dut.hidden_next[j]:dut.hidden[j])!==expected[j*7+:7])$fatal(1,"hidden vector mismatch");hidden_checks=hidden_checks+1;end end endtask
    task math_begin;begin idle;@(negedge clk);clock_enabled=0;clk=0;end endtask
    task math_end;begin dut.state=dut.IDLE;dut.autoregressive=0;clock_enabled=1;end endtask
    task rom_case(input integer address,input signed [31:0] expected);begin rom_address=address;#1;if($signed(rom_value)!==expected)$fatal(1,"ROM address=%0d expected=%0d actual=%0d",address,expected,$signed(rom_value));rom_checks=rom_checks+1;end endtask
    task product_case(input signed [31:0] coefficient,input signed [31:0] value,input signed [31:0] acc,input signed [31:0] expected);
        begin dut.state=dut.IDLE;dut.accumulator=acc;force dut.weight=coefficient;force dut.mac_hidden=value;#1;
            if($signed(dut.product)!==coefficient*value || $signed(dut.biased_weight)!==coefficient*64 || $signed(dut.completed_accumulator)!==expected)$fatal(1,"signed product/full carry range");
            product_checks=product_checks+1;release dut.weight;release dut.mac_hidden;#1;end endtask
{bias_probe}
    task restart(input integer asynchronous,input [H*7-1:0] expected);begin
        @(negedge clk);input_valid=0;start_generate=0;output_ready=0;
        if(asynchronous)begin #2;rst_n=0;#1;if(output_valid!==0 || output_token!==0 || input_ready!==0 || busy!==1)$fatal(1,"reset not asynchronous");
            for(j=0;j<H;j=j+1)if(dut.hidden[j]!==0)$fatal(1,"async context reset");#1;rst_n=1;end
        else begin clear=1;@(negedge clk);clear=0;end idle;hidden_case(expected,0);end endtask
    task encode(input [4:0] token,input [H*7-1:0] expected);begin idle;@(negedge clk);input_valid=1;input_token=token;start_cycle=cycles;
        @(negedge clk);input_valid=0;idle;hidden_case(expected,0);encoder_transactions=encoder_transactions+1;
        if(encoder_transactions<5)$display("ENCODER_CYCLES %0d",cycles-start_cycle);end endtask
    task arbitrary_encode(input [H*7-1:0] vector,input [4:0] token,input [H*7-1:0] expected);begin
        math_begin;for(j=0;j<H;j=j+1)dut.hidden[j]=vector[j*7+:7];math_end;encode(token,expected);end endtask
    task arbitrary_decode(input [H*7-1:0] frozen_context,input [4:0] previous,input [6:0] position,input [H*7-1:0] expected,input [4:0] expected_token);begin
        math_begin;for(j=0;j<H;j=j+1)dut.hidden[j]=frozen_context[j*7+:7];
        dut.token=previous;dut.reply_count=position;dut.autoregressive=1;dut.neuron=0;dut.index=0;dut.logit_token=0;
        dut.best_score={-(1<<(acc-1))};dut.best_token=0;dut.state=dut.WX;clock_enabled=1;
        wait_output;hidden_case(expected,1);hidden_case(frozen_context,0);if(output_token!==expected_token)$fatal(1,"arbitrary conditional token/position");
        decoder_cases=decoder_cases+1;restart(0,{ref.packed(bos)});end endtask
    task begin_generation;begin idle;@(negedge clk);start_generate=1;start_cycle=cycles;previous_accept=-1;@(negedge clk);start_generate=0;end endtask
    task accept(input [4:0] expected,input [H*7-1:0] decoder,input [H*7-1:0] frozen_context,input integer position,input integer sample);
        integer stall,k;begin wait_output;valid_cycle=cycles;
        if(output_token!==expected)$fatal(1,"token mismatch position=%0d expected=%0d actual=%0d",position,expected,output_token);
        hidden_case(decoder,1);hidden_case(frozen_context,0);held=output_token;stall=(position+sample+31)%13;
        for(k=0;k<stall;k=k+1)begin @(negedge clk);if(output_valid!==1 || output_token!==held || input_ready || !busy)$fatal(1,"held output changed");hold_checks=hold_checks+1;end
        output_ready=1;@(negedge clk);output_ready=0;accepted_cycle=cycles;
        if(sample>=0 && sample<5)$display("OUTPUT_CYCLES %0d %0d %0d %0d %0d %0d",sample,position,expected,valid_cycle-start_cycle,previous_accept<0?-1:valid_cycle-previous_accept,stall);
        previous_accept=accepted_cycle;token_checks=token_checks+1;end endtask
    task finish_generation;begin if(!input_ready || busy || output_valid)$fatal(1,"EOS completion");end endtask
    task enable_cap;begin force dut.weight=forced_weight;{bias_force} #1;end endtask
    task disable_cap;begin release dut.weight;{bias_release}cap_kind=0;#1;end endtask
    task abort_case(input integer offset,input integer asynchronous,input integer encoder,input [H*7-1:0] expected);begin
        restart(0,expected);@(negedge clk);if(encoder)begin input_token=0;input_valid=1;end else start_generate=1;
        @(negedge clk);input_valid=0;start_generate=0;repeat(offset)@(negedge clk);restart(asynchronous,expected);aborts=aborts+1;end endtask
    initial begin
        if(dut.HIDDEN!=H || dut.WEIGHT_BITS!=WB || dut.WEIGHT_FRACTION!=FRACTION || dut.ACC_BITS!=ACC || dut.CONDITIONAL!=1 || dut.INDEPENDENT_CONTEXT!=1)$fatal(1,"unexpected serial model parameters");
        repeat(2)@(negedge clk);rst_n=1;idle;
{chr(10).join(body)}
        $display("PASS serial_fused rom_checks=%0d product_checks=%0d bo_lookup_checks=%0d hidden_checks=%0d encoder_transactions=%0d decoder_cases=%0d token_checks=%0d hold_checks=%0d aborts=%0d cap_generations=%0d prefix_checks=%0d output_rows=%0d complete_outputs=%0d tie_checks=%0d cycles=%0d",rom_checks,product_checks,bo_lookup_checks,hidden_checks,encoder_transactions,decoder_cases,token_checks,hold_checks,aborts,cap_generations,prefix_checks,output_rows,complete_outputs,tie_checks,cycles);$finish;
    end
endmodule
'''
    path=out/'serial_fused_tb.v';path.write_text(tb)
    return path,reports,acc,first


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights',required=True,type=Path)
    parser.add_argument('--rom',required=True,type=Path)
    parser.add_argument('--core',required=True,type=Path)
    parser.add_argument('--iverilog-root',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--fused-bias',action='store_true')
    parser.add_argument('--random-vectors',type=int,default=32)
    parser.add_argument('--random-prompts',type=int,default=24)
    parser.add_argument('--timeout',type=int,default=600)
    args=parser.parse_args()
    limits=dict(memory_max=int(Path('/sys/fs/cgroup/memory.max').read_text()),memory_swap_max=int(Path('/sys/fs/cgroup/memory.swap.max').read_text()),cgroup=Path('/proc/self/cgroup').read_text().strip())
    assert limits['memory_max']==16*1024**3 and limits['memory_swap_max']==0,limits
    weights_path,rom_path,core_path=args.weights.resolve(),args.rom.resolve(),args.core.resolve()
    protected=[weights_path,rom_path,core_path,Path(__file__).resolve(),Path(ref.__file__).resolve()]
    before={str(path):ref.digest(path) for path in protected}
    w=json.loads(weights_path.read_text());h=ref.validate_weights(w)
    assert h==16 and w['weight_bits']==5 and w['weight_fraction_bits']==4
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    rng=random.Random(0x3516)
    vectors=[[0]*h,[-64]*h,[63]*h,[63 if i%2 else -64 for i in range(h)],[-64 if i%2 else 63 for i in range(h)]]
    vectors.extend([[rng.randrange(-64,64) for _ in range(h)] for _ in range(args.random_vectors)])
    prompts=['hi','hello','bye','thanks','how are you','','a',' ','z','what is your name']
    prompts.extend(''.join(rng.choice(ref.ALPHABET) for _ in range(rng.randrange(1,20))) for _ in range(args.random_prompts))
    tb,generations,acc,interval=make_tb(w,out,args.fused_bias,vectors,prompts)
    bound=bounds(w,acc)
    root=args.iverilog_root.resolve();library=next((p for p in (root/'lib/x86_64-linux-gnu/ivl',root/'lib/ivl') if p.is_dir()),None)
    assert library is not None
    executable=out/'serial.vvp';started=time.monotonic()
    command=[str(root/'bin/iverilog'),'-B',str(library),'-g2012','-s','serial_fused_tb','-o',str(executable),str(rom_path),str(core_path),str(tb)]
    compiled=subprocess.run(command,text=True,capture_output=True,timeout=args.timeout);(out/'compile.log').write_text(compiled.stdout+compiled.stderr)
    if compiled.returncode:raise RuntimeError(compiled.stderr)
    done=subprocess.run([str(root/'bin/vvp'),str(executable)],text=True,capture_output=True,timeout=args.timeout)
    log=done.stdout+done.stderr;(out/'rtl.log').write_text(log)
    if done.returncode or 'PASS serial_fused' not in log:raise RuntimeError(log[-10000:])
    after={str(path):ref.digest(path) for path in protected};assert before==after,'Frozen serial proof source changed'
    counts={key:int(value) for key,value in re.findall(r'(\w+)=(\d+)',log.split('PASS serial_fused')[-1])}
    timing=[]
    for line in log.splitlines():
        if line.startswith('OUTPUT_CYCLES '):
            sample,position,token,first,following,stall=map(int,line.split()[1:]);timing.append(dict(sample=sample,position=position,token=token,generate_to_valid_cycles=first,previous_accept_to_valid_cycles=following,backpressure_cycles=stall))
    encoder=[int(value) for value in re.findall(r'ENCODER_CYCLES (\d+)',log)]
    assert encoder and all(value==306 for value in encoder)
    assert all(row['generate_to_valid_cycles']==interval for row in timing if row['position']==0)
    assert all(row['previous_accept_to_valid_cycles']==interval-1 for row in timing if row['position']>0)
    assert counts['rom_checks']==2048 and counts['decoder_cases']==1920 and counts['cap_generations']==6 and counts['aborts']==44
    report=dict(passed=True,scope='Accepted frozen weights; exact ROM, signed integer prefixes and protocol proof. Cap/tie overrides exist only inside TB.',
                fused_output_argmax=True,fused_output_bias=args.fused_bias,hidden=h,counts=counts,timing=timing,encoder_cycle_observations=encoder,
                first_output_valid_cycles=interval,output_token_interval_cycles=interval,arithmetic_bounds=bound,generation_samples=generations,
                decoder_previous_token_coverage=list(range(30)),decoder_position_coverage=list(range(64)),exhaustive_product_coefficients=list(range(-16,16)),exhaustive_product_hidden_values=list(range(-64,64)),
                rom_unreachable_control_words_zero=34,
                sources_sha256=after,testbench_sha256=ref.digest(tb),rtl_log_sha256=ref.digest(out/'rtl.log'),seconds=round(time.monotonic()-started,3),**limits)
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True,counts=counts,first_output_valid_cycles=interval,output_token_interval_cycles=interval),indent=2))


if __name__=='__main__':main()
