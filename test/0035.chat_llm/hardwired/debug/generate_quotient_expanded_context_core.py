#!/usr/bin/env python3
"""Keep the original raw decoder datapath with an exact narrow quotient cache.

PROJECT stores q=floor((context·Wc+64Bh+ROUND)/2**F). Reads re-expand q<<F;
WX/WP and ACT remain unchanged. Re-expanded decoder sums are multiples of
2**F, so its existing ROUND adds no second quantization effect.
"""
import argparse,hashlib,json,re,shutil
from pathlib import Path
from generate_cached_context_core import compile_core as raw_core,once
from generate_quotient_context_core import quotient_bounds


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def compile_core(source,bits):
    source=raw_core(source,bits)
    source=once(source,
        'cached_projection = {{(ACC_BITS-CACHE_BITS){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron]};',
        "cached_projection = {{(ACC_BITS-CACHE_BITS-WEIGHT_FRACTION){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron], {WEIGHT_FRACTION{1'b0}}};")
    marker='    wire signed [ACC_BITS-1:0] completed_accumulator = adder_a + product_even + product_odd;'
    source=once(source,marker,marker+'''
    wire signed [ACC_BITS-1:0] projection_quotient = (completed_accumulator + ROUND_BIAS) >>> WEIGHT_FRACTION;''')
    source=once(source,'context_cache[neuron] <= completed_accumulator[CACHE_BITS-1:0];',
        'context_cache[neuron] <= projection_quotient[CACHE_BITS-1:0];')
    source=once(source,'// Exact raw sum: every possible value fits CACHE_BITS.',
        '// Unclipped exact quotient; decoder reads restore its scale by shifting.')
    assert 'decoder_embedding' not in source and 'activation_value' not in source
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();base,out=(p.resolve() for p in (args.baseline,args.output))
    assert not out.exists(),'Preserve all previous cache prototypes'
    w=json.loads((base/'model/weights.json').read_text())
    assert w['hidden']==16 and w['hidden_scale']==64
    assert (w['weight_bits'],w['weight_fraction_bits']) in ((5,4),(6,5))
    assert w['decoder']=='conditional_previous_character_and_reply_position' and w['independent_context_projection']
    source=(base/'chat_lm.v').read_text()
    for name,value in (('WEIGHT_BITS',w['weight_bits']),('WEIGHT_FRACTION',w['weight_fraction_bits'])):
        assert int(re.search(r'parameter integer '+name+r' = (\d+)',source)[1])==value
    rows,bits=quotient_bounds(w)
    assert bits+w['weight_fraction_bits']<=w['weight_bits']+11
    protected={str(p):sha(p) for p in base.rglob('*') if p.is_file() and p.suffix in ('.v','.json','.vh','.py')}
    target=out/'test/0035.chat_llm';shutil.copytree(base,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    (target/'chat_lm.v').write_text(compile_core(source,bits))
    assert all(sha(Path(p))==h for p,h in protected.items())
    metadata={'kind':'Exact unclipped quotient cache with unchanged raw decoder arithmetic',
        'hidden':16,'weight_bits':w['weight_bits'],'weight_fraction_bits':w['weight_fraction_bits'],
        'cache_bits':bits,'cache_rows':16,'cache_interval_bounds':rows,
        'cache_stores':'floor((raw_context_dot_product+64*Bh+ROUND_BIAS)/2**WEIGHT_FRACTION)',
        'decoder_cache_read_expansion':'q << WEIGHT_FRACTION',
        'projection_accumulator_remains_raw_until_final_quotient':True,'cache_clipping':False,
        'WX_and_WP_original_raw_shift64_preserved':True,'original_ACT_rounded_wire_preserved':True,
        'existing_ACT_round_has_no_effect_on_integral_expanded_decoder_sum':True,
        'original_prompt_and_decoder_banks_preserved':True,
        'cache_invalidated_on_reset_clear_or_accepted_input':True,
        'projection_startup_cycles_static':144,'input_token_cycles_static':178,
        'first_output_after_new_context_cycles_static':498,'steady_output_token_cycles_static':354,
        'repeated_generation_without_new_input_first_cycles_static':354,
        'core_sha256':sha(target/'chat_lm.v'),'rom_sha256':sha(target/'model/weights.v'),
        'weights_sha256':sha(target/'model/weights.json'),'source_sha256':protected,
        'area_algebra_rtl_and_native_proofs_pending':True}
    (out/'architecture.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(json.dumps({key:metadata[key] for key in ('core_sha256','rom_sha256','weights_sha256','cache_bits')},indent=2))


if __name__=='__main__':main()
