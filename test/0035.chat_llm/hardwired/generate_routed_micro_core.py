#!/usr/bin/env python3
"""Factor fixed neural microterm routing into shared source and shift selectors.

The model still consists of compiled sparse connections and constant shift
controls. There is no coefficient ROM, coefficient bus, or multiplier. A shared
hidden-value selector and shifter replace many duplicated data-routing gates.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from generate_hardwired import csd, literal
from generate_micro_core import compile_core as compile_static_core


def compile_core(weights):
    source,info=compile_static_core(weights)
    h=weights['hidden'];ni=(h-1).bit_length()
    conditional=info['conditional_decoder']
    visible=list(range(27))+[28]
    rows={role:{col:[(i,sign,shift) for i in range(h) for sign,shift in csd(matrix[i][col])]
                for col in columns}
          for role,matrix,columns in [('r',weights['wh'],range(h)),('o',weights['wo'],visible)]}
    if conditional:
        rows['c']={col:[(i,sign,shift) for i in range(h)
                       for sign,shift in csd(weights['wc'][i][col])]
                   for col in range(h)}
    ti=max(3,(info['maximum_row_microterms']-1).bit_length())
    max_shift=max((shift for group in rows.values() for terms in group.values()
                   for _,_,shift in terms),default=0)
    si=max(1,max_shift.bit_length())
    ob=info['operand_bits']
    declarations=[
        f'reg [{ni-1}:0] source_neuron;',f'reg [{si-1}:0] source_shift;',
        'reg source_valid;',f'reg signed [OPERAND_BITS-1:0] position_operand;',
        'wire signed [6:0] source_hidden='+
        ('(state==OUT_MAC)?hidden_next[source_neuron]:hidden[source_neuron];' if conditional else
         'hidden[source_neuron];'),
        f'wire signed [OPERAND_BITS-1:0] extended_hidden=$signed({{{{{ob-7}{{source_hidden[6]}}}},source_hidden}});',
        'wire signed [OPERAND_BITS-1:0] shifted_hidden=extended_hidden <<< source_shift;',
        'wire signed [OPERAND_BITS-1:0] operand='+
        ('(state==POSITION)?position_operand:' if conditional else '')+
        "(source_valid?shifted_hidden:{OPERAND_BITS{1'b0}});",
    ]
    source=source.replace('reg signed [OPERAND_BITS-1:0] operand;', '\n'.join(declarations))
    start=source.index('always @* begin operand=0;')
    end=source.index('\nalways @(posedge clk',start)
    route=['always @* begin source_neuron=0;source_shift=0;source_valid=0;',
           'position_operand=0;subtract_term=0;last_term=1;case(state)']
    if conditional:
        route.append('POSITION:begin case({neuron,term_index})')
        for col in range(h):
            for bit in range(6):
                value=weights['wp'][bit][col]*64
                route.append(f"{ni+ti}'d{(col<<ti)+bit}:begin position_operand=reply_count[{bit}]?{literal(value,ob)}:{ob}'sd0;last_term={int(bit==5)};end")
        route.append('default:begin end endcase end')

    def group_route(group,selector,width):
        route.append(f'case({selector})')
        for col,terms in group.items():
            for term,(index,sign,shift) in enumerate(terms):
                route.append(f"{width}'d{(col<<ti)+term}:begin source_neuron={ni}'d{index};source_shift={si}'d{shift};source_valid=1;subtract_term={int(sign<0)};last_term={int(term==len(terms)-1)};end")
        route.append('default:begin end endcase')

    route.append('MAC:begin')
    if conditional:
        route.append('if(autoregressive)begin')
        group_route(rows['c'],'{neuron,term_index}',ni+ti)
        route.append('end else begin')
        group_route(rows['r'],'{neuron,term_index}',ni+ti)
        route.append('end')
    else:group_route(rows['r'],'{neuron,term_index}',ni+ti)
    route.append('end OUT_MAC:begin')
    group_route(rows['o'],'{logit_token,term_index}',5+ti)
    route.append('end default:begin end endcase end')
    source=source[:start]+'\n'.join(route)+source[end:]
    info.update(kind='fixed sparse CSD microterms with shared source routing and shifter',
                source_routing='compiled constant source-index/shift/sign control gates',
                shared_hidden_selectors=2 if conditional else 1,shared_shifters=1,
                coefficient_roms=0,general_multipliers=0)
    return source,info


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--repo',type=Path,required=True)
    args=p.parse_args()
    weights=json.loads(args.weights.read_text())
    source,info=compile_core(weights)
    out=args.output.resolve()
    assert not out.exists(),'Preserve frozen candidate directories.'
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


if __name__=='__main__':main()
