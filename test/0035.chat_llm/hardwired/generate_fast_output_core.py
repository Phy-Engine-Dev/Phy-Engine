#!/usr/bin/env python3
"""Fuse output bias and argmax into the fixed-operator accumulation cycles.

Output chunk zero starts from the constant bias. Its final chunk updates the
argmax immediately, saving two clocks per vocabulary row. The same accumulator
adder handles recurrence and logits; no reply lookup or extra state is added.
This is an isolated candidate generator until Linux RTL and SAV acceptance pass.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from generate_hardwired import literal
from generate_routed_lane_core import compile_core as compile_operator_core


def signed_width(values):
    low=min(values+[0]);high=max(values+[0])
    return max(2,(~low).bit_length()+1 if low<0 else low.bit_length()+1,
               high.bit_length()+1)


def factor_embedding(source,weights,info):
    """Separate narrow Wx and Bh lookups; retain every original default case."""
    h=weights['hidden'];ni=(h-1).bit_length()
    wx_bits=signed_width([value for row in weights['wx'] for value in row])
    bias_bits=signed_width(weights['bh'])
    sum_bits=signed_width([weights['wx'][token][col]+weights['bh'][col]
                           for token in range(30) for col in range(h)])
    embedding_marker='always @* begin embedding_sum=0;case({token,neuron})'
    bias_marker='always @* begin output_bias=0;case(logit_token)'
    assert source.count(embedding_marker)==1,'The base embedding lookup changed.'
    assert source.count(bias_marker)==1,'The base output bias lookup changed.'
    begin=source.index(embedding_marker)
    end=source.index(bias_marker,begin)
    lines=[f'reg signed [{wx_bits-1}:0] embedding_weight;',
           f'reg signed [{bias_bits-1}:0] embedding_bias;',
           f'wire signed [{sum_bits-1}:0] embedding_added=embedding_weight+embedding_bias;',
           f'wire signed [ACC_BITS-1:0] embedding_extended=embedding_added;',
           'assign embedding_sum=embedding_extended <<< 6;',
           'always @* begin embedding_weight=0;case({token,neuron})']
    for token,row in enumerate(weights['wx']):
        for col,value in enumerate(row):
            if value:
                lines.append(f"{5+ni}'d{(token<<ni)+col}:embedding_weight={literal(value,wx_bits)};")
    # token30/31 and neuron>=H remain embedding_sum=0, including the bias.
    # Although the byte frontend supplies valid tokens, the core port is 5bit.
    lines += ['default:begin end endcase end',
              'always @* begin embedding_bias=0;if(token<30)begin case(neuron)']
    for col,value in enumerate(weights['bh']):
        if value:
            lines.append(f"{ni}'d{col}:embedding_bias={literal(value,bias_bits)};")
    lines.append('default:begin end endcase end end')
    declaration='reg signed [ACC_BITS-1:0] embedding_sum,output_bias;'
    assert source.count(declaration)==1,'The base embedding declaration changed.'
    source=source[:begin]+'\n'.join(lines)+'\n'+source[end:]
    source=source.replace(declaration,'wire signed [ACC_BITS-1:0] embedding_sum;reg signed [ACC_BITS-1:0] output_bias;')
    info.update(factored_embedding=True,embedding_weight_bits=wx_bits,
                embedding_bias_bits=bias_bits,embedding_sum_coefficient_bits=sum_bits)
    return source


def compile_core(weights,lanes,row_chunks=False,factor_embedding_lookup=False):
    source,info=compile_operator_core(weights,lanes)
    if factor_embedding_lookup:
        source=factor_embedding(source,weights,info)
    h=weights['hidden']
    visible=list(range(27))+[28]
    input_chunks_by_row={col:max(1,(sum(bool(weights['wh'][i][col]) for i in range(h))+lanes-1)//lanes)
                         for col in range(h)}
    output_chunks_by_row={col:max(1,(sum(bool(weights['wo'][i][col]) for i in range(h))+lanes-1)//lanes)
                          for col in visible}
    extra_control=[]
    def last_chunk(group,selector,name,maximum):
        if not row_chunks or len(set(group.values()))==1:
            count=next(iter(group.values())) if row_chunks else maximum
            return str(count-1)
        bits=max(1,(max(info['input_mac_chunks'],info['output_mac_chunks'])-1).bit_length())
        extra_control.extend([f'reg [{bits-1}:0] {name};',
                              f'always @* begin {name}=0;case({selector})'])
        for col,count in group.items():
            if count>1:
                width=(h-1).bit_length() if selector=='neuron' else 5
                extra_control.append(f"{width}'d{col}:{name}={bits}'d{count-1};")
        extra_control.append('default:begin end endcase end')
        return name
    input_last=last_chunk(input_chunks_by_row,'neuron','input_last_chunk',info['input_mac_chunks'])
    output_last=last_chunk(output_chunks_by_row,'logit_token','output_last_chunk',info['output_mac_chunks'])
    if extra_control:
        marker='wire better=logit_token==0 || accumulator>best_score;integer j;'
        assert source.count(marker)==1
        source=source.replace(marker,'\n'.join(extra_control)+'\n'+marker)
    input_end=f'MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={info["input_mac_chunks"]-1})state<=ACT;'
    assert source.count(input_end)==1,'The base recurrence schedule changed.'
    source=source.replace(input_end,f'MAC:begin accumulator<=accumulator+lane_sum;if(chunk=={input_last})state<=ACT;')
    original='wire better=logit_token==0 || accumulator>best_score;integer j;'
    assert source.count(original)==1,'The base argmax structure changed.'
    replacement='\n'.join([
        'wire signed [ACC_BITS-1:0] adder_a=(state==OUT_MAC && chunk==0)?output_bias:accumulator;',
        'wire signed [ACC_BITS-1:0] accumulated=adder_a+lane_sum;',
        'wire better=logit_token==0 || accumulated>best_score;integer j;',
    ])
    source=source.replace(original,replacement)
    # Recurrence continues to add to its initialized embedding accumulator.
    assert source.count('accumulator<=accumulator+lane_sum;')==2,'The base accumulator updates changed.'
    source=source.replace('accumulator<=accumulator+lane_sum;', 'accumulator<=accumulated;')
    output_bias_state='OUT_BIAS:begin accumulator<=output_bias;chunk<=0;state<=OUT_MAC;end\n'
    assert source.count(output_bias_state)==1,'The base output bias state changed.'
    source=source.replace(output_bias_state,'')
    assert source.count('OUT_MAC:begin accumulator<=accumulated;')==1,'The base output MAC changed.'
    assert source.count('\nWAIT_OUT:')==1,'The base output handshake changed.'
    assert source.count('OUT_CHECK:begin')==1,'The base output comparison changed.'
    start=source.index('OUT_MAC:begin accumulator<=accumulated;')
    end=source.index('\nWAIT_OUT:',start)
    assert 'OUT_CHECK:begin' in source[start:end]
    chunks=info['output_mac_chunks']
    # accumulated includes the current final product chunk. Comparing the old
    # registered accumulator here would drop the last one or two neural edges.
    head=[
        'OUT_MAC:begin accumulator<=accumulated;',
        f'if(chunk=={output_last})begin',
        'if(better)begin best_score<=accumulated;best_token<=logit_token;end',
        "if(logit_token==28)begin output_token<=(reply_count>=MAX_REPLY-1)?5'd28:(better?logit_token:best_token);output_valid<=1;state<=WAIT_OUT;end",
        "else begin logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;chunk<=0;end",
        "end else chunk<=chunk+1'b1;end",
    ]
    source=source[:start]+'\n'.join(head)+source[end:]
    # Both the initial generate request and the recurrent state commit begin
    # at logit zero/chunk zero. Unused enum labels are harmless and make source
    # comparisons with the original operator candidate easier to audit.
    assert source.count('state<=OUT_BIAS;')==2
    source=source.replace('state<=OUT_BIAS;', 'chunk<=0;state<=OUT_MAC;')
    out_cycles=sum(output_chunks_by_row.values()) if row_chunks else 28*chunks
    enc=sum(count+2 for count in input_chunks_by_row.values())+1 if row_chunks else info['input_compute_cycles']
    fixed_interval=info['reply_token_interval_cycles_without_backpressure']
    info.update(kind='shared fixed neural operators with fused output bias and argmax',
                fused_output_bias=True,fused_output_argmax=True,
                factored_embedding=factor_embedding_lookup,
                variable_row_chunks=row_chunks,
                input_chunks_by_row=input_chunks_by_row,
                output_chunks_by_row=output_chunks_by_row,
                input_compute_cycles=enc,
                output_logit_cycles=out_cycles,
                first_reply_compute_cycles=out_cycles,
                reply_compute_cycles=enc+out_cycles,
                reply_token_interval_cycles_without_backpressure=enc+out_cycles+1,
                saved_clocks_per_output_token=fixed_interval-(enc+out_cycles+1),
                validation_status='unverified isolated candidate; test on Linux before selection')
    return source,info


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--lanes',type=int,default=2)
    p.add_argument('--row-chunks',action='store_true',
                   help='Stop each fixed row after its final nonzero edge chunk.')
    p.add_argument('--factor-embedding',action='store_true',
                   help='Factor Wx and Bh into narrow fixed lookups plus a shared add.')
    args=p.parse_args()
    weights=json.loads(args.weights.read_text())
    source,info=compile_core(weights,args.lanes,args.row_chunks,args.factor_embedding)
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
