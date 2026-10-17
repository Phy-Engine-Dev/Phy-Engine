#!/usr/bin/env python3
"""Fixed sparse products routed into shared arithmetic lanes.

Coefficient constants are compiled into CSD shift/add circuits. The routing
selects products, not weights. A single shared tree sums the selected lanes;
this avoids building an independent wide adder tree for every neural row.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from generate_hardwired import csd, literal, shifted_sum
from model_contract import validate_model


def compile_core(weights, lanes):
    contract=validate_model(weights)
    h, frac = contract['hidden'],contract['weight_fraction_bits']
    assert h >= 2
    conditional=weights.get('decoder') == 'conditional_previous_character_and_reply_position'
    assert weights['hidden_scale'] == 64
    assert not conditional or ('wc' in weights and 'wp' in weights)
    assert lanes in (1, 2, 3, 4, 8)
    matrices = {'r':weights['wh'], 'o':weights['wo']}
    if conditional:matrices['c']=weights['wc']
    visible = list(range(27)) + [28]
    rows = {key:{col:[(i, matrix[i][col]) for i in range(h) if matrix[i][col]]
                 for col in (visible if key == 'o' else range(h))}
            for key, matrix in matrices.items()}
    max_edges = max(len(row) for group in rows.values() for row in group.values())
    mac_chunks = max(1, math.ceil(max_edges / lanes))
    position_chunks = math.ceil(6 / lanes) if conditional else 0
    chunk_bits = max(1, (max(mac_chunks, position_chunks)-1).bit_length())
    ni = (h-1).bit_length()
    # Effective fixed coefficients can exceed the learned signed range (for
    # example an identity residual +4 in a learned int3 model). Derive the
    # routing width from actual products and position constants, never from a
    # nominal quantizer width that would silently truncate the residual.
    product_values=[endpoint*value for group in rows.values() for row in group.values()
                    for _,value in row for endpoint in (-64,63)]
    if conditional:product_values += [64*value for row in weights['wp'] for value in row]
    product_low=min(product_values,default=0);product_high=max(product_values,default=0)
    pb=max(7,(~product_low).bit_length()+1 if product_low<0 else product_low.bit_length()+1,
           product_high.bit_length()+1 if product_high>=0 else (~product_high).bit_length()+1)
    sb = pb + math.ceil(math.log2(lanes))
    bounds={}
    for key,group in rows.items():
        for col,row in group.items():
            bound=64*sum(abs(value) for _,value in row)
            if key=='o':bound+=64*abs(weights['bo'][col])
            else:
                bound+=64*max(abs(weights['wx'][t][col]+weights['bh'][col]) for t in range(30))
                if key=='c':bound+=64*sum(abs(weights['wp'][b][col]) for b in range(6))
                bound+=1 << (frac-1)
            bounds[f'{key}_{col}']=bound
    acc=max(3,max(bounds.values()).bit_length()+1)
    pool = {'hidden':set(), 'hidden_next':set()}
    for key, group in rows.items():
        pool['hidden_next' if key=='o' and conditional else 'hidden'].update(pair for row in group.values() for pair in row)

    def pname(bank, i, value):
        return f"p_{'n' if bank=='hidden_next' else 'h'}_{i}_{'m' if value<0 else 'p'}{abs(value)}"

    lines = ["// Generated fixed neural edges; no coefficient ROM, coefficient bus or multiplier.",
        "module chat_lm #(parameter integer MAX_REPLY=64) (",
        "input wire clk,input wire rst_n,input wire clear,input wire input_valid,",
        "input wire [4:0] input_token,output wire input_ready,input wire start_generate,",
        "output reg output_valid,output reg [4:0] output_token,input wire output_ready,output wire busy);",
        f"localparam integer HIDDEN={h},ACC_BITS={acc},PRODUCT_BITS={pb},SUM_BITS={sb};",
        "localparam [3:0] IDLE=0,INIT=1,POSITION=2,MAC=3,ACT=4,COMMIT=5,OUT_BIAS=6,OUT_MAC=7,OUT_CHECK=8,WAIT_OUT=9;",
        "reg [3:0] state;reg [4:0] token,logit_token,best_token;",
        f"reg [{ni-1}:0] neuron;reg [{chunk_bits-1}:0] chunk;",
        "reg autoregressive;reg [6:0] reply_count;",
        "reg signed [6:0] hidden[0:HIDDEN-1],hidden_next[0:HIDDEN-1];",
        "reg signed [ACC_BITS-1:0] accumulator,best_score;",
        "reg signed [ACC_BITS-1:0] embedding_sum,output_bias;",
        f"wire signed [ACC_BITS-1:0] rounded=(accumulator+{acc}'sd{1<<(frac-1)}) >>> {frac};",
        "wire signed [6:0] activation=(rounded>63)?7'sd63:((rounded < -64)?-7'sd64:rounded[6:0]);",
        "wire better=logit_token==0 || accumulator>best_score;integer j;",
        "assign input_ready=state==IDLE;assign busy=state!=IDLE;"]
    for bank, pairs in pool.items():
        for i,value in sorted(pairs):
            # Product-specific exact width reduces the constant shift/add gates;
            # routing sign extends all products to PRODUCT_BITS.
            low,high=sorted([-64*value,63*value])
            width=max(2,(~low).bit_length()+1 if low<0 else low.bit_length()+1,
                      high.bit_length()+1 if high>=0 else (~high).bit_length()+1)
            ext = f"$signed({{{{{width-7}{{{bank}[{i}][6]}}}},{bank}[{i}]}})" if width>=7 else f"$signed({bank}[{i}])"
            parts = []
            for sign, shift in csd(value):
                part = f"({ext} <<< {shift})" if shift else ext
                parts.append(('−' if sign<0 else '')+part)
            expression=shifted_sum(parts).replace('−','-')
            lines.append(f"wire signed [{width-1}:0] {pname(bank,i,value)}={expression};")
    for lane in range(lanes):
        lines += [f"reg signed [PRODUCT_BITS-1:0] lane_{lane};", "always @* begin",
                  f"lane_{lane}=0;case(state)"]
        if conditional:
            lines.append("POSITION:begin case({neuron,chunk})")
            for col in range(h):
                for phase in range(position_chunks):
                    bit = phase*lanes+lane
                    if bit<6 and weights['wp'][bit][col]:
                        value=weights['wp'][bit][col]*64
                        lines.append(f"{ni+chunk_bits}'d{col*(1<<chunk_bits)+phase}: lane_{lane}=reply_count[{bit}]?{literal(value,pb)}:{pb}'sd0;")
            lines.append("default:begin end endcase end")
        lines.append("MAC:begin case({autoregressive,neuron,chunk})" if conditional else
                     "MAC:begin case({neuron,chunk})")
        for key, flag in ([('r',0),('c',1)] if conditional else [('r',0)]):
            for col,row in rows[key].items():
                for phase in range(mac_chunks):
                    edge=phase*lanes+lane
                    if edge<len(row):
                        i,value=row[edge]
                        selector=((flag*(1<<ni)+col)<<chunk_bits)+phase
                        lines.append(f"{int(conditional)+ni+chunk_bits}'d{selector}:lane_{lane}={pname('hidden',i,value)};")
        lines += ["default:begin end endcase end", "OUT_MAC:begin case({logit_token,chunk})"]
        for col,row in rows['o'].items():
            for phase in range(mac_chunks):
                edge=phase*lanes+lane
                if edge<len(row):
                    i,value=row[edge]
                    lines.append(f"{5+chunk_bits}'d{(col<<chunk_bits)+phase}:lane_{lane}={pname('hidden_next' if conditional else 'hidden',i,value)};")
        lines += ["default:begin end endcase end", "default:begin end endcase end"]
    terms=[f"$signed({{{{{sb-pb}{{lane_{i}[PRODUCT_BITS-1]}}}},lane_{i}}})" if sb>pb else f"lane_{i}" for i in range(lanes)]
    lines.append(f"wire signed [SUM_BITS-1:0] lane_sum={shifted_sum(terms)};")
    lines += ["always @* begin embedding_sum=0;case({token,neuron})"]
    for t in range(30):
        for col in range(h):
            value=(weights['wx'][t][col]+weights['bh'][col])*64
            if value:lines.append(f"{5+ni}'d{(t<<ni)+col}:embedding_sum={literal(value,acc)};")
    lines += ["default:begin end endcase end", "always @* begin output_bias=0;case(logit_token)"]
    for t in visible:
        if weights['bo'][t]:lines.append(f"5'd{t}:output_bias={literal(weights['bo'][t]*64,acc)};")
    lines += ["default:begin end endcase end"]
    reset = ["state<=INIT;token<=29;neuron<=0;chunk<=0;logit_token<=0;best_token<=0;",
             "accumulator<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};autoregressive<=0;reply_count<=0;",
             "output_valid<=0;output_token<=0;for(j=0;j<HIDDEN;j=j+1)hidden[j]<=0;"]
    lines += ["always @(posedge clk or negedge rst_n)begin if(!rst_n)begin"]+reset+[
        "end else if(clear)begin"]+reset+["end else begin case(state)",
        "IDLE:begin if(input_valid)begin token<=input_token;neuron<=0;autoregressive<=0;state<=INIT;end",
        ("else if(start_generate)begin token<=27;neuron<=0;autoregressive<=1;reply_count<=0;state<=INIT;end end" if conditional else
         "else if(start_generate)begin autoregressive<=1;reply_count<=0;logit_token<=0;best_token<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};state<=OUT_BIAS;end end"),
        ("INIT:begin accumulator<=embedding_sum;chunk<=0;state<=autoregressive?POSITION:MAC;end" if conditional else
         "INIT:begin accumulator<=embedding_sum;chunk<=0;state<=MAC;end"),
        (f"POSITION:begin accumulator<=accumulator+lane_sum;if(chunk=={position_chunks-1})begin chunk<=0;state<=MAC;end else chunk<=chunk+1'b1;end" if conditional else ""),
        f"MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={mac_chunks-1})state<=ACT;else chunk<=chunk+1'b1;end",
        "ACT:begin hidden_next[neuron]<=activation;if(neuron==HIDDEN-1)state<=COMMIT;else begin neuron<=neuron+1'b1;state<=INIT;end end",
        ("COMMIT:begin if(!autoregressive)begin for(j=0;j<HIDDEN;j=j+1)hidden[j]<=hidden_next[j];state<=IDLE;end" if conditional else
         "COMMIT:begin for(j=0;j<HIDDEN;j=j+1)hidden[j]<=hidden_next[j];if(!autoregressive)state<=IDLE;"),
        "else begin logit_token<=0;best_token<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};state<=OUT_BIAS;end end",
        "OUT_BIAS:begin accumulator<=output_bias;chunk<=0;state<=OUT_MAC;end",
        f"OUT_MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={mac_chunks-1})state<=OUT_CHECK;else chunk<=chunk+1'b1;end",
        "OUT_CHECK:begin if(better)begin best_score<=accumulator;best_token<=logit_token;end",
        "if(logit_token==28)begin output_token<=(reply_count>=MAX_REPLY-1)?5'd28:(better?logit_token:best_token);output_valid<=1;state<=WAIT_OUT;end",
        "else begin logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;state<=OUT_BIAS;end end",
        "WAIT_OUT:if(output_ready)begin output_valid<=0;if(output_token==28)begin autoregressive<=0;state<=IDLE;end",
        "else begin token<=output_token;neuron<=0;reply_count<=reply_count+1'b1;state<=INIT;end end",
        "default:state<=IDLE;endcase end end endmodule", ""]
    input_cycles=h*(mac_chunks+2)+1
    reply_cycles=h*(mac_chunks+position_chunks+2)+1+28*(mac_chunks+2)
    info={'kind':'fixed learned edge products routed into shared constant arithmetic lanes',
          'hidden':h,'lanes':lanes,'max_row_fan_in':max_edges,'mac_chunks':mac_chunks,'position_chunks':position_chunks,
          'product_bits':pb,'lane_sum_bits':sb,'acc_bits':acc,'general_multipliers':0,'coefficient_roms':0,
          'product_value_range':[product_low,product_high],
          'model_contract':contract,
          'conditional_decoder':conditional,
          'prefix_absolute_bounds':bounds,
          'fixed_products':sum(len(v)for v in pool.values()),'input_compute_cycles':input_cycles,
          'first_reply_compute_cycles':reply_cycles if conditional else 28*(mac_chunks+2),
          'reply_compute_cycles':reply_cycles,'reply_token_interval_cycles_without_backpressure':reply_cycles+1}
    return '\n'.join(lines),info


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--lanes',type=int,default=4)
    args=parser.parse_args()
    weights=json.loads(args.weights.read_text())
    source,info=compile_core(weights,args.lanes)
    out=args.output.resolve()
    assert not out.exists(),'Preserve frozen candidate source directories.'
    out.mkdir(parents=True)
    (out/'chat_lm.v').write_text(source)
    (out/'weights.json').write_text(json.dumps(weights,indent=2)+'\n')
    base=args.repo.resolve()/'test/0035.chat_llm'
    top=(base/'chat_top.v').read_text().replace('`include "model/weights.v"\n','')
    for name in ('chat_byte_input.v','chat_byte_terminal.v'):
        top=top.replace('`include "'+name+'"','`include "'+os.path.relpath(base/name,out)+'"')
    (out/'chat_top.v').write_text(top)
    info['weights_sha256']=hashlib.sha256(args.weights.read_bytes()).hexdigest()
    info['core_sha256']=hashlib.sha256(source.encode()).hexdigest()
    (out/'architecture.json').write_text(json.dumps(info,indent=2)+'\n')
    print(json.dumps(info,indent=2))


if __name__=='__main__':main()
