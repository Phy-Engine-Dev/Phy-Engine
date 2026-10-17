#!/usr/bin/env python3
"""Stage an exact raw Wc-context+Bh cache over the proven paired core.

The prompt and Q6 decoder banks remain unchanged. A separate signed cache is
filled once per context, without rounding or clipping; its width is proven
from every actual coefficient and the complete Q6 input range.
"""
import argparse,hashlib,json,re,shutil
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def interval_bounds(w):
    rows=[]
    for row in range(w['hidden']):
        coefficients=[w['wc'][source][row] for source in range(w['hidden'])]
        low=64*w['bh'][row]+sum(-64*c if c>=0 else 63*c for c in coefficients)
        high=64*w['bh'][row]+sum(63*c if c>=0 else -64*c for c in coefficients)
        bits=max(high,-low-1).bit_length()+1
        rows.append(dict(row=row,minimum=low,maximum=high,signed_bits=bits))
    return rows,max(row['signed_bits'] for row in rows)


def once(source,old,new):
    assert source.count(old)==1,old
    return source.replace(old,new)


def compile_core(source,cache_bits):
    assert 'product_even + product_odd' in source and 'output_bias_weight' in source
    source=once(source,'    parameter integer CONDITIONAL = 1,',
        f'    parameter integer CACHE_BITS = {cache_bits},\n    parameter integer CONDITIONAL = 1,')
    source=once(source,'OUT_BIAS=6, OUT_MAC=7, OUT_CHECK=8, WAIT_OUT=9, POSITION=10;',
        'OUT_BIAS=6, OUT_MAC=7, OUT_CHECK=8, WAIT_OUT=9, POSITION=10, PROJECT=11;')
    source=once(source,'    reg signed [6:0] hidden_next [0:HIDDEN-1];',
        '''    reg signed [6:0] hidden_next [0:HIDDEN-1];
    reg signed [CACHE_BITS-1:0] context_cache [0:HIDDEN-1];
    reg context_cached;
    wire signed [ACC_BITS-1:0] cached_projection = {{(ACC_BITS-CACHE_BITS){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron]};''')
    source=once(source,'            MAC: address = ((INDEPENDENT_CONTEXT && autoregressive) ? WC_BASE : WH_BASE) + neuron * HIDDEN + index;',
        '''            MAC: address = WH_BASE + neuron * HIDDEN + index;
            PROJECT: address = WC_BASE + neuron * HIDDEN + index;''')
    marker='\n            reply_count <= 0;\n'
    assert source.count(marker)==2
    source=source.replace(marker,marker+'            context_cached <= 0;\n')
    source=once(source,'                        token <= input_token;',
        '                        context_cached <= 0;\n                        token <= input_token;')
    source=once(source,'''                        if (CONDITIONAL) begin
                            token <= 5'd27;
                            neuron <= 0;
                            state <= WX;
                        end''',
        '''                        if (CONDITIONAL) begin
                            token <= 5'd27;
                            neuron <= 0;
                            index <= 0;
                            accumulator <= 0;
                            state <= context_cached ? WX : BH;
                        end''')
    source=once(source,'''                WX: begin
                    accumulator <= biased_weight;
                    state <= BH;
                end''',
        '''                WX: begin
                    accumulator <= (CONDITIONAL && autoregressive) ? biased_weight + cached_projection : biased_weight;
                    state <= (CONDITIONAL && autoregressive) ? POSITION : BH;
                    index <= 0;
                end''')
    source=once(source,'                    state <= (CONDITIONAL && autoregressive) ? POSITION : MAC;',
        '                    state <= (CONDITIONAL && autoregressive) ? (context_cached ? POSITION : PROJECT) : MAC;')
    source=once(source,'''                    if (index == 5) begin
                        index <= 0;
                        state <= MAC;
                    end''',
        '''                    if (index == 5) begin
                        index <= 0;
                        state <= (CONDITIONAL && autoregressive) ? ACT : MAC;
                    end''')
    source=once(source,'                MAC: begin',
        '''                PROJECT: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-2) begin
                        // Exact raw sum: every possible value fits CACHE_BITS.
                        context_cache[neuron] <= completed_accumulator[CACHE_BITS-1:0];
                        index <= 0;
                        accumulator <= 0;
                        if (neuron == HIDDEN-1) begin
                            context_cached <= 1;
                            neuron <= 0;
                            state <= WX;
                        end else begin
                            neuron <= neuron + 1'b1;
                            state <= BH;
                        end
                    end else index <= index + 2;
                end
                MAC: begin''')
    source=source.replace('// One paired ROM address reads adjacent original coefficients; MAC indices remain even.',
        '// Paired reads fill an exact raw context cache once; ordinary MAC and projection indices remain even.')
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();base,out=(p.resolve() for p in (args.baseline,args.output))
    assert not out.exists(),'Preserve every previous product and candidate'
    w=json.loads((base/'model/weights.json').read_text())
    assert w['hidden']==16 and (w['weight_bits'],w['weight_fraction_bits']) in ((5,4),(6,5))
    assert w['decoder']=='conditional_previous_character_and_reply_position' and w['independent_context_projection']
    source=(base/'chat_lm.v').read_text()
    for name,value in (('WEIGHT_BITS',w['weight_bits']),('WEIGHT_FRACTION',w['weight_fraction_bits'])):
        assert int(re.search(r'parameter integer '+name+r' = (\d+)',source)[1])==value
    rows,bits=interval_bounds(w)
    assert bits<=w['weight_bits']+11
    protected={str(p):sha(p) for p in base.rglob('*') if p.is_file() and p.suffix in ('.v','.json','.vh','.py')}
    target=out/'test/0035.chat_llm'
    shutil.copytree(base,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    (target/'chat_lm.v').write_text(compile_core(source,bits))
    assert all(sha(Path(p))==h for p,h in protected.items())
    metadata={'kind':'Exact cached raw context projection over paired static-bias core',
        'hidden':16,'weight_bits':w['weight_bits'],'weight_fraction_bits':w['weight_fraction_bits'],
        'cache_bits':bits,'cache_rows':16,'cache_raw_interval_bounds':rows,
        'cache_includes_hidden_bias':True,'cache_rounding_or_clipping':False,
        'original_prompt_and_decoder_banks_preserved':True,'cache_invalidated_on_reset_clear_or_accepted_input':True,
        'projection_startup_cycles_static':144,'input_token_cycles_static':178,
        'first_output_after_new_context_cycles_static':498,'steady_output_token_cycles_static':354,
        'repeated_generation_without_new_input_first_cycles_static':354,
        'core_sha256':sha(target/'chat_lm.v'),'rom_sha256':sha(target/'model/weights.v'),
        'weights_sha256':sha(target/'model/weights.json'),'source_sha256':protected,
        'area_and_correctness_pending':True}
    (out/'architecture.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(json.dumps(metadata,indent=2))


if __name__=='__main__':main()
