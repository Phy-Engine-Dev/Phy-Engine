#!/usr/bin/env python3
"""Compile int3 neural edges into shared fixed operators with static routing.

Each lane contains identity, shift-by-one, shift-by-two and one triple adder.
Compiled control gates select the source and operator. This has no coefficient
memory or general multiplier, and operates on several learned edges per clock.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
from generate_lane_core import compile_core as compile_static_lanes


def compile_core(weights,lanes):
    assert weights.get('decoder')!='conditional_previous_character_and_reply_position'
    assert lanes in (1,2,3,4)
    h=weights['hidden'];ni=(h-1).bit_length()
    visible=list(range(27))+[28]
    rows={role:{col:[(i,matrix[i][col]) for i in range(h) if matrix[i][col]] for col in columns}
          for role,matrix,columns in [('r',weights['wh'],range(h)),('o',weights['wo'],visible)]}
    assert all(abs(value)<=4 for group in rows.values() for row in group.values() for _,value in row)
    source,info=compile_static_lanes(weights,lanes)
    input_chunks=max(1,math.ceil(max(map(len,rows['r'].values()))/lanes))
    output_chunks=max(1,math.ceil(max(map(len,rows['o'].values()))/lanes))
    chunk_bits=max(1,(max(input_chunks,output_chunks)-1).bit_length())
    # Remove coefficient-specific products. Only one triple circuit per lane
    # remains; powers of two are fixed wires from the shared selected source.
    source=re.sub(r'^wire signed \[[^\]]+\] p_[hn]_\d+_[mp]\d+=.*;\n','',source,flags=re.M)
    start=source.index('reg signed [PRODUCT_BITS-1:0] lane_0;')
    end=source.index('wire signed [SUM_BITS-1:0] lane_sum=',start)
    body=[]
    for lane in range(lanes):
        extension='{{'+str(info['product_bits']-7)+'{selected_'+str(lane)+'[6]}},selected_'+str(lane)+'}'
        body += [f'reg [{ni-1}:0] source_{lane};',f'reg [2:0] operator_{lane};',
                 f'reg negative_{lane};',f'wire signed [6:0] selected_{lane}=hidden[source_{lane}];',
                 f'wire signed [PRODUCT_BITS-1:0] extended_{lane}=$signed({extension});',
                 f'wire signed [PRODUCT_BITS-1:0] doubled_{lane}=extended_{lane} <<< 1;',
                 f'wire signed [PRODUCT_BITS-1:0] tripled_{lane}=doubled_{lane}+extended_{lane};',
                 f'wire signed [PRODUCT_BITS-1:0] quadrupled_{lane}=extended_{lane} <<< 2;',
                 f'reg signed [PRODUCT_BITS-1:0] operated_{lane};',
                 f'wire signed [PRODUCT_BITS-1:0] lane_{lane}=negative_{lane}?-operated_{lane}:operated_{lane};',
                 f'always @* begin operated_{lane}=0;case(operator_{lane})',
                 f'1:operated_{lane}=extended_{lane};2:operated_{lane}=doubled_{lane};',
                 f'3:operated_{lane}=tripled_{lane};4:operated_{lane}=quadrupled_{lane};',
                 'default:begin end endcase end',
                 f'always @* begin source_{lane}=0;operator_{lane}=0;negative_{lane}=0;case(state)']
        for role,state,selector,width,chunks in [('r','MAC','{neuron,chunk}',ni+chunk_bits,input_chunks),
                                                ('o','OUT_MAC','{logit_token,chunk}',5+chunk_bits,output_chunks)]:
            body.append(f'{state}:begin case({selector})')
            for col,row in rows[role].items():
                for phase in range(chunks):
                    edge=phase*lanes+lane
                    if edge<len(row):
                        index,value=row[edge]
                        body.append(f"{width}'d{(col<<chunk_bits)+phase}:begin source_{lane}={ni}'d{index};operator_{lane}=3'd{abs(value)};negative_{lane}={int(value<0)};end")
            body.append('default:begin end endcase end')
        body.append('default:begin end endcase end')
    source=source[:start]+'\n'.join(body)+'\n'+source[end:]
    original_chunks=info['mac_chunks']
    source=source.replace(f'MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={original_chunks-1})state<=ACT;',
                          f'MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={input_chunks-1})state<=ACT;')
    source=source.replace(f'OUT_MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={original_chunks-1})state<=OUT_CHECK;',
                          f'OUT_MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={output_chunks-1})state<=OUT_CHECK;')
    enc=h*(input_chunks+2)+1
    out=28*(output_chunks+2)
    info.update(kind='shared fixed identity/shift/triple neural operators with compiled sparse routing',
                routing='constant source/operator/sign controls compiled into logic gates',
                input_mac_chunks=input_chunks,output_mac_chunks=output_chunks,
                fixed_products=0,shared_triple_adders=lanes,
                input_compute_cycles=enc,first_reply_compute_cycles=out,
                reply_compute_cycles=enc+out,
                reply_token_interval_cycles_without_backpressure=enc+out+1)
    return source,info


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--lanes',type=int,default=2)
    args=p.parse_args()
    weights=json.loads(args.weights.read_text())
    source,info=compile_core(weights,args.lanes)
    out=args.output.resolve();assert not out.exists(),'Preserve frozen candidates.'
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
