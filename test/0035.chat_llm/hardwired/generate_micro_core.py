#!/usr/bin/env python3
"""Compile fixed neural connections into serial CSD shift/add microterms.

Each learned coefficient becomes statically connected signed power-of-two
terms. Routing selects those wires, never a coefficient or a general product.
One full-adder chain and the existing two hidden-state banks are reused.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from generate_hardwired import csd, literal
from model_contract import validate_model


def compile_core(w):
    contract = validate_model(w)
    h, wb, frac = contract['hidden'], contract['effective_weight_bits'], contract['weight_fraction_bits']
    assert h >= 2 and w['hidden_scale'] == 64
    assert 1 <= frac and wb >= 2
    conditional = w.get('decoder') == 'conditional_previous_character_and_reply_position'
    assert not conditional or ('wc' in w and 'wp' in w)
    visible = list(range(27)) + [28]
    ni = (h-1).bit_length()
    rows = {}
    for role, matrix, columns in [('r', w['wh'], range(h)),
                                  ('o', w['wo'], visible)]:
        rows[role] = {col: [(i, sign, shift) for i in range(h)
                           for sign, shift in csd(matrix[i][col])]
                      for col in columns}
    if conditional:
        rows['c'] = {col: [(i, sign, shift) for i in range(h)
                          for sign, shift in csd(w['wc'][i][col])]
                     for col in range(h)}
    maximum_terms = max(1, *(len(row) for group in rows.values() for row in group.values()))
    ti = max(3, (maximum_terms-1).bit_length())
    # Intermediate CSD prefixes must fit as well as the final dot product.
    # Absolute partial sums are conservative, including all token/position
    # biases, for every possible signed Q6 hidden vector.
    bounds = {}
    for role, group in rows.items():
        for col, terms in group.items():
            prefix = 64 * sum(1 << shift for _, _, shift in terms)
            if role == 'o':
                prefix += 64 * abs(w['bo'][col])
            else:
                prefix += 64 * max(abs(w['wx'][t][col]+w['bh'][col]) for t in range(30))
                if role == 'c':
                    prefix += 64 * sum(abs(w['wp'][b][col]) for b in range(6))
                prefix += 1 << (frac-1)
            bounds[f'{role}_{col}'] = prefix
    operand_bits = max(7, 7 + max((shift for group in rows.values()
                                 for terms in group.values() for _, _, shift in terms), default=0))
    # Position constants are already signed integers, unlike a routed hidden
    # value whose sign is applied by the shared adder. Infer their width from
    # actual values, including positive fixed terms beyond learned precision.
    if conditional:
        position_values = [0] + [value * 64 for row in w['wp'] for value in row]
        position_bits = max(value.bit_length()+1 if value >= 0 else (-value-1).bit_length()+1
                            for value in position_values)
        operand_bits = max(operand_bits, position_bits)
    acc = max(3, operand_bits+1, max(bounds.values()).bit_length()+1)
    assert operand_bits <= acc
    states = 'IDLE=0,INIT=1,POSITION=2,MAC=3,ACT=4,COMMIT=5,OUT_BIAS=6,OUT_MAC=7,OUT_CHECK=8,WAIT_OUT=9'
    a = [
        '// Generated hardwired neural shifts and signed additions; no coefficient ROM or multiplier.',
        'module chat_lm #(parameter integer MAX_REPLY=64) (',
        'input wire clk,input wire rst_n,input wire clear,input wire input_valid,',
        'input wire [4:0] input_token,output wire input_ready,input wire start_generate,',
        'output reg output_valid,output reg [4:0] output_token,input wire output_ready,output wire busy);',
        f'localparam integer HIDDEN={h},ACC_BITS={acc},OPERAND_BITS={operand_bits};',
        f'localparam [3:0] {states};',
        'reg [3:0] state;reg [4:0] token,logit_token,best_token;',
        f'reg [{ni-1}:0] neuron;reg [{ti-1}:0] term_index;',
        'reg autoregressive;reg [6:0] reply_count;',
        'reg signed [6:0] hidden[0:HIDDEN-1],hidden_next[0:HIDDEN-1];',
        'reg signed [ACC_BITS-1:0] accumulator,best_score,embedding_sum,output_bias;',
        'reg signed [OPERAND_BITS-1:0] operand;',
        'reg subtract_term,last_term;',
        f'wire signed [ACC_BITS-1:0] rounded=(accumulator+{acc}\'sd{1 << (frac-1)}) >>> {frac};',
        "wire signed [6:0] activation=(rounded>63)?7'sd63:((rounded < -64)?-7'sd64:rounded[6:0]);",
        'wire better=logit_token==0 || accumulator>best_score;integer j;',
        'assign input_ready=state==IDLE;assign busy=state!=IDLE;',
        '// One explicit add/subtract carry chain, with sign extension before inversion.',
        'wire [ACC_BITS-1:0] extended_operand=$signed(operand);',
        'wire [ACC_BITS-1:0] adder_b=extended_operand ^ {ACC_BITS{subtract_term}};',
        'wire [ACC_BITS:0] carry;wire [ACC_BITS-1:0] accumulated;',
        'assign carry[0]=subtract_term;',
        'genvar bit_index;generate for(bit_index=0;bit_index<ACC_BITS;bit_index=bit_index+1)begin:add_chain',
        'assign accumulated[bit_index]=accumulator[bit_index]^adder_b[bit_index]^carry[bit_index];',
        'assign carry[bit_index+1]=(accumulator[bit_index]&adder_b[bit_index])|',
        ' (accumulator[bit_index]&carry[bit_index])|(adder_b[bit_index]&carry[bit_index]);',
        'end endgenerate',
    ]
    a += ['always @* begin embedding_sum=0;case({token,neuron})']
    for token in range(30):
        for col in range(h):
            v = (w['wx'][token][col]+w['bh'][col])*64
            if v:
                a.append(f"{5+ni}'d{(token << ni)+col}:embedding_sum={literal(v,acc)};")
    a += ['default:begin end endcase end', 'always @* begin output_bias=0;case(logit_token)']
    for token in visible:
        if w['bo'][token]:
            a.append(f"5'd{token}:output_bias={literal(w['bo'][token]*64,acc)};")
    a += ['default:begin end endcase end',
          'always @* begin operand=0;subtract_term=0;last_term=1;case(state)']
    if conditional:
        a += ['POSITION:begin case({neuron,term_index})']
        for col in range(h):
            for bit in range(6):
                v = w['wp'][bit][col]*64
                a.append(f"{ni+ti}'d{(col << ti)+bit}:begin operand=reply_count[{bit}]?{literal(v,operand_bits)}:{operand_bits}'sd0;last_term={int(bit==5)};end")
        a += ['default:begin end endcase end']

    def route(group, bank, selector, width, flag=None):
        a.append(f'case({selector})')
        for col, terms in group.items():
            for k, (index, sign, shift) in enumerate(terms):
                key = (col << ti)+k
                if flag is not None:
                    key += flag << (ni+ti)
                ext = f'$signed({{{{{operand_bits-7}{{{bank}[{index}][6]}}}},{bank}[{index}]}})'
                expr = f'({ext} <<< {shift})' if shift else ext
                a.append(f"{width}'d{key}:begin operand={expr};subtract_term={int(sign<0)};last_term={int(k==len(terms)-1)};end")
        a.append('default:begin end endcase')

    a.append('MAC:begin')
    if conditional:
        a.append('if(autoregressive)begin')
        route(rows['c'], 'hidden', '{neuron,term_index}', ni+ti)
        a.append('end else begin')
        route(rows['r'], 'hidden', '{neuron,term_index}', ni+ti)
        a.append('end')
    else:
        route(rows['r'], 'hidden', '{neuron,term_index}', ni+ti)
    a.append('end OUT_MAC:begin')
    route(rows['o'], 'hidden_next' if conditional else 'hidden', '{logit_token,term_index}', 5+ti)
    a += ['end default:begin end endcase end']
    reset = ['state<=INIT;token<=29;neuron<=0;term_index<=0;logit_token<=0;best_token<=0;',
             "accumulator<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};autoregressive<=0;reply_count<=0;",
             'output_valid<=0;output_token<=0;for(j=0;j<HIDDEN;j=j+1)hidden[j]<=0;']
    a += ['always @(posedge clk or negedge rst_n)begin if(!rst_n)begin'] + reset + [
        'end else if(clear)begin'] + reset + [
        'end else begin case(state)',
        'IDLE:begin if(input_valid)begin token<=input_token;neuron<=0;autoregressive<=0;state<=INIT;end',
        'else if(start_generate)begin autoregressive<=1;reply_count<=0;']
    if conditional:
        a.append('token<=27;neuron<=0;state<=INIT;')
    else:
        a.append("logit_token<=0;best_token<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};state<=OUT_BIAS;")
    a += ['end end', 'INIT:begin accumulator<=embedding_sum;term_index<=0;']
    a.append('state<=autoregressive?POSITION:MAC;end' if conditional else 'state<=MAC;end')
    if conditional:
        a.append('POSITION:begin accumulator<=accumulated;if(last_term)begin term_index<=0;state<=MAC;end else term_index<=term_index+1\'b1;end')
    a += ['MAC:begin accumulator<=accumulated;if(last_term)state<=ACT;else term_index<=term_index+1\'b1;end',
          'ACT:begin hidden_next[neuron]<=activation;if(neuron==HIDDEN-1)state<=COMMIT;else begin neuron<=neuron+1\'b1;state<=INIT;end end',
          'COMMIT:begin']
    if conditional:
        a.append('if(!autoregressive)begin for(j=0;j<HIDDEN;j=j+1)hidden[j]<=hidden_next[j];end')
    else:
        a.append('for(j=0;j<HIDDEN;j=j+1)hidden[j]<=hidden_next[j];')
    a += ['if(autoregressive)begin logit_token<=0;best_token<=0;best_score<={1\'b1,{(ACC_BITS-1){1\'b0}}};state<=OUT_BIAS;end else state<=IDLE;end',
          'OUT_BIAS:begin accumulator<=output_bias;term_index<=0;state<=OUT_MAC;end',
          'OUT_MAC:begin accumulator<=accumulated;if(last_term)state<=OUT_CHECK;else term_index<=term_index+1\'b1;end',
          'OUT_CHECK:begin if(better)begin best_score<=accumulator;best_token<=logit_token;end',
          "if(logit_token==28)begin output_token<=(reply_count>=MAX_REPLY-1)?5'd28:(better?logit_token:best_token);output_valid<=1;state<=WAIT_OUT;end",
          "else begin logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;state<=OUT_BIAS;end end",
          'WAIT_OUT:if(output_ready)begin output_valid<=0;if(output_token==28)begin autoregressive<=0;state<=IDLE;end',
          'else begin token<=output_token;neuron<=0;reply_count<=reply_count+1\'b1;state<=INIT;end end',
          'default:state<=IDLE;endcase end end endmodule', '']
    def cycles(role):
        return sum(2+max(1,len(row)) for row in rows[role].values())
    enc = cycles('r')+1
    out = cycles('o')
    dec = cycles('c')+6*h+1 if conditional else enc
    metadata = {'kind': 'fixed CSD neural microterms, single explicit add/sub carry chain',
                'hidden':h,'conditional_decoder':conditional,'acc_bits':acc,
                'integer_model_contract':contract,
                'operand_bits':operand_bits,'maximum_row_microterms':maximum_terms,
                'input_compute_cycles':enc,'output_logit_cycles':out,
                'first_reply_compute_cycles':dec+out if conditional else out,
                'reply_token_interval_cycles_without_backpressure':dec+out+1,
                'general_multipliers':0,'coefficient_roms':0,
                'prefix_absolute_bounds':bounds,'prefix_bound_method':'All absolute CSD partial magnitudes plus every embedding, bias and position term; includes rounding.',
                'role_microterms':{role:{str(k):len(v) for k,v in group.items()} for role,group in rows.items()}}
    return '\n'.join(a), metadata


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--repo',type=Path,required=True)
    args=p.parse_args()
    w=json.loads(args.weights.read_text())
    source,info=compile_core(w)
    out=args.output.resolve()
    assert not out.exists(), 'Preserve frozen candidate source directories.'
    out.mkdir(parents=True)
    (out/'chat_lm.v').write_text(source)
    (out/'weights.json').write_bytes(args.weights.read_bytes())
    base=args.repo.resolve()/'test/0035.chat_llm'
    top=(base/'chat_top.v').read_text().replace('`include "model/weights.v"\n','')
    for name in ('chat_byte_input.v','chat_byte_terminal.v'):
        top=top.replace('`include "'+name+'"','`include "'+os.path.relpath(base/name,out)+'"')
    (out/'chat_top.v').write_text(top)
    info['weights_sha256']=hashlib.sha256(args.weights.read_bytes()).hexdigest()
    info['core_sha256']=hashlib.sha256(source.encode()).hexdigest()
    (out/'architecture.json').write_text(json.dumps(info,indent=2)+'\n')
    print(json.dumps(info,indent=2))


if __name__=='__main__':
    main()
