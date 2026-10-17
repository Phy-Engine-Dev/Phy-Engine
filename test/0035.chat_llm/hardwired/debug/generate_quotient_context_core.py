#!/usr/bin/env python3
"""Stage exact unclipped context quotient caching over a paired conditional core.

Every remaining WX/WP term is a multiple of64. F=4/5 divides64, so
floor((B+C+ROUND)/2**F)=floor((B+ROUND)/2**F)+C/2**F exactly.
The projection retains raw accumulator prefixes until the final quotient;
encoder rounding and the final Q6 saturation are preserved.
"""
import argparse,hashlib,json,re,shutil
from pathlib import Path
from generate_cached_context_core import compile_core as raw_core,interval_bounds,once


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def quotient_bounds(w):
    raw_rows,_=interval_bounds(w)
    fraction=w['weight_fraction_bits'];scale=1<<fraction;rounding=scale//2
    assert 64%scale==0
    rows=[]
    for row in raw_rows:
        low=(row['minimum']+rounding)//scale
        high=(row['maximum']+rounding)//scale
        bits=max(high,-low-1).bit_length()+1
        rows.append({**row,'quotient_minimum':low,'quotient_maximum':high,'quotient_signed_bits':bits})
    return rows,max(row['quotient_signed_bits'] for row in rows)


def compile_core(source,bits):
    source=raw_core(source,bits)
    marker='    wire signed [ACC_BITS-1:0] cached_projection = {{(ACC_BITS-CACHE_BITS){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron]};'
    source=once(source,marker,marker+'''
    wire signed [ACC_BITS-1:0] decoder_embedding = {{(ACC_BITS-WEIGHT_BITS-(6-WEIGHT_FRACTION)){weight[WEIGHT_BITS-1]}}, weight, {(6-WEIGHT_FRACTION){1'b0}}};''')
    marker='    wire signed [ACC_BITS-1:0] completed_accumulator = adder_a + product_even + product_odd;'
    source=once(source,marker,marker+'''
    wire signed [ACC_BITS-1:0] projection_quotient = (completed_accumulator + ROUND_BIAS) >>> WEIGHT_FRACTION;
    wire signed [ACC_BITS-1:0] activation_value = (CONDITIONAL && autoregressive) ? accumulator : rounded;''')
    source=once(source,'accumulator <= (CONDITIONAL && autoregressive) ? biased_weight + cached_projection : biased_weight;',
        'accumulator <= (CONDITIONAL && autoregressive) ? decoder_embedding + cached_projection : biased_weight;')
    source=once(source,'if (reply_count[index]) accumulator <= accumulator + biased_weight;',
        'if (reply_count[index]) accumulator <= accumulator + decoder_embedding;')
    source=once(source,'context_cache[neuron] <= completed_accumulator[CACHE_BITS-1:0];',
        'context_cache[neuron] <= projection_quotient[CACHE_BITS-1:0];')
    source=once(source,'// Exact raw sum: every possible value fits CACHE_BITS.',
        '// Exact unclipped quotient: later additions are integral at this scale.')
    source=once(source,"if (rounded > 21'sd63)","if (activation_value > 21'sd63)")
    source=once(source,"else if (rounded < -21'sd64)","else if (activation_value < -21'sd64)")
    source=once(source,'else hidden_next[neuron] <= rounded[6:0];',
        'else hidden_next[neuron] <= activation_value[6:0];')
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();base,out=(p.resolve() for p in (args.baseline,args.output))
    assert not out.exists(),'Preserve all raw-cache prototypes and previous products'
    w=json.loads((base/'model/weights.json').read_text())
    assert w['hidden']==16 and w['hidden_scale']==64
    assert (w['weight_bits'],w['weight_fraction_bits']) in ((5,4),(6,5))
    assert w['decoder']=='conditional_previous_character_and_reply_position' and w['independent_context_projection']
    source=(base/'chat_lm.v').read_text()
    for name,value in (('WEIGHT_BITS',w['weight_bits']),('WEIGHT_FRACTION',w['weight_fraction_bits'])):
        assert int(re.search(r'parameter integer '+name+r' = (\d+)',source)[1])==value
    rows,bits=quotient_bounds(w)
    protected={str(p):sha(p) for p in base.rglob('*') if p.is_file() and p.suffix in ('.v','.json','.vh','.py')}
    target=out/'test/0035.chat_llm'
    shutil.copytree(base,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    (target/'chat_lm.v').write_text(compile_core(source,bits))
    assert all(sha(Path(p))==h for p,h in protected.items())
    metadata={'kind':'Exact unclipped context quotient cache over paired static-bias core',
        'hidden':16,'weight_bits':w['weight_bits'],'weight_fraction_bits':w['weight_fraction_bits'],
        'cache_bits':bits,'cache_rows':16,'cache_interval_bounds':rows,
        'cache_stores':'floor((raw_context_dot_product + 64*Bh + ROUND_BIAS)/2**WEIGHT_FRACTION)',
        'projection_accumulator_remains_raw_until_final_quotient':True,'cache_clipping':False,
        'decoder_remaining_addends_exact_integer_coefficients_shifted_by_6_minus_fraction':True,
        'decoder_activation_no_second_rounding':True,'encoder_rounding_unchanged':True,
        'original_prompt_and_decoder_banks_preserved':True,
        'cache_invalidated_on_reset_clear_or_accepted_input':True,
        'projection_startup_cycles_static':144,'input_token_cycles_static':178,
        'first_output_after_new_context_cycles_static':498,'steady_output_token_cycles_static':354,
        'repeated_generation_without_new_input_first_cycles_static':354,
        'core_sha256':sha(target/'chat_lm.v'),'rom_sha256':sha(target/'model/weights.v'),
        'weights_sha256':sha(target/'model/weights.json'),'source_sha256':protected,
        'area_algebra_rtl_and_native_proofs_pending':True}
    (out/'architecture.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(json.dumps(metadata,indent=2))


if __name__=='__main__':main()
