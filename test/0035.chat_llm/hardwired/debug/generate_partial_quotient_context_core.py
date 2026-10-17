#!/usr/bin/env python3
"""Stage an exact prefix-row quotient cache over the paired static-bias core.

Only the first CACHE_ROWS neurons retain Wc-context+Bh quotients. Other
decoder neurons keep the original Bh/position/Wc paired-MAC path. Restoring
each cached quotient to the raw scale permits the unchanged ACT rounding.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from generate_cached_context_core import compile_core as raw_core, interval_bounds, once


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cache_bounds(weights, count):
    raw_rows, _ = interval_bounds(weights)
    fraction = weights['weight_fraction_bits']
    scale = 1 << fraction
    rounding = scale // 2
    rows = []
    for row in raw_rows[:count]:
        low = (row['minimum'] + rounding) // scale
        high = (row['maximum'] + rounding) // scale
        bits = max(high, -low - 1).bit_length() + 1
        rows.append(dict(row, quotient_minimum=low, quotient_maximum=high,
                         quotient_signed_bits=bits))
    return rows, max(row['quotient_signed_bits'] for row in rows)


def compile_core(source, cache_bits, count):
    source = raw_core(source, cache_bits)
    source = once(source,
        f'    parameter integer CACHE_BITS = {cache_bits},',
        f'    parameter integer CACHE_BITS = {cache_bits},\n'
        f'    parameter integer CACHE_ROWS = {count},')
    source = once(source,
        '    reg signed [CACHE_BITS-1:0] context_cache [0:HIDDEN-1];',
        '    reg signed [CACHE_BITS-1:0] context_cache [0:CACHE_ROWS-1];')
    source = once(source,
        '    wire signed [ACC_BITS-1:0] cached_projection = {{(ACC_BITS-CACHE_BITS){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron]};',
        '''    wire cached_row = neuron < CACHE_ROWS;
    wire signed [ACC_BITS-1:0] cached_projection = {{(ACC_BITS-CACHE_BITS-WEIGHT_FRACTION){context_cache[neuron][CACHE_BITS-1]}}, context_cache[neuron], {WEIGHT_FRACTION{1'b0}}};''')
    source = once(source,
        '            MAC: address = WH_BASE + neuron * HIDDEN + index;',
        '            MAC: address = ((INDEPENDENT_CONTEXT && autoregressive) ? WC_BASE : WH_BASE) + neuron * HIDDEN + index;')
    source = once(source,
        '''                    accumulator <= (CONDITIONAL && autoregressive) ? biased_weight + cached_projection : biased_weight;
                    state <= (CONDITIONAL && autoregressive) ? POSITION : BH;''',
        '''                    accumulator <= (CONDITIONAL && autoregressive && cached_row) ? biased_weight + cached_projection : biased_weight;
                    state <= (CONDITIONAL && autoregressive && cached_row) ? POSITION : BH;''')
    source = once(source,
        '                        state <= (CONDITIONAL && autoregressive) ? ACT : MAC;',
        '                        state <= (CONDITIONAL && autoregressive && cached_row) ? ACT : MAC;')
    marker = '    wire signed [ACC_BITS-1:0] completed_accumulator = adder_a + product_even + product_odd;'
    source = once(source, marker, marker + '''
    wire signed [ACC_BITS-1:0] projection_quotient = (completed_accumulator + ROUND_BIAS) >>> WEIGHT_FRACTION;''')
    source = once(source,
        '                        // Exact raw sum: every possible value fits CACHE_BITS.\n'
        '                        context_cache[neuron] <= completed_accumulator[CACHE_BITS-1:0];',
        '                        // Store an unclipped quotient; restore its raw scale on read.\n'
        '                        context_cache[neuron] <= projection_quotient[CACHE_BITS-1:0];')
    source = once(source,
        '''                        if (neuron == HIDDEN-1) begin
                            context_cached <= 1;''',
        '''                        if (neuron == CACHE_ROWS-1) begin
                            context_cached <= 1;''')
    assert 'activation_value' not in source
    assert "if (rounded > 21'sd63)" in source
    assert "else if (rounded < -21'sd64)" in source
    assert 'else hidden_next[neuron] <= rounded[6:0];' in source
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--cache-rows', type=int, choices=(4, 8, 16), required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    base, out = (path.resolve() for path in (args.baseline, args.output))
    assert not out.exists(), 'Preserve all previous cache candidates and releases'
    weights = json.loads((base / 'model/weights.json').read_text())
    assert weights['hidden'] == 16 and weights['hidden_scale'] == 64
    bits, fraction = weights['weight_bits'], weights['weight_fraction_bits']
    assert (bits, fraction) in ((5, 4), (6, 5))
    assert weights['decoder'] == 'conditional_previous_character_and_reply_position'
    assert weights['independent_context_projection'] and 64 % (1 << fraction) == 0
    source = (base / 'chat_lm.v').read_text()
    assert 'context_cache' not in source, 'Use the unchanged paired static-bias core as baseline'
    for name, value in (('WEIGHT_BITS', bits), ('WEIGHT_FRACTION', fraction)):
        assert int(re.search(r'parameter integer ' + name + r' = (\d+)', source)[1]) == value
    rows, cache_bits = cache_bounds(weights, args.cache_rows)
    accumulator_bits = bits + 11
    assert cache_bits + fraction <= accumulator_bits
    limit = 1 << (accumulator_bits - 1)
    rounding = 1 << (fraction - 1)
    for row in rows:
        assert -limit <= row['minimum'] and row['maximum'] + rounding < limit
        assert -limit <= row['quotient_minimum'] * (1 << fraction)
        assert row['quotient_maximum'] * (1 << fraction) < limit
    protected = {str(path): sha(path) for path in base.rglob('*')
                 if path.is_file() and path.suffix in ('.v', '.json', '.vh', '.py')}
    helpers = [Path(__file__).resolve(), Path(__file__).with_name('generate_cached_context_core.py').resolve()]
    helper_sha = {str(path): sha(path) for path in helpers}
    target = out / 'test/0035.chat_llm'
    shutil.copytree(base, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (target / 'chat_lm.v').write_text(compile_core(source, cache_bits, args.cache_rows))
    assert protected == {path: sha(Path(path)) for path in protected}
    assert helper_sha == {path: sha(Path(path)) for path in helper_sha}
    startup = 9 * args.cache_rows
    metadata = {
        'kind': 'Exact partial unclipped quotient cache with original raw decoder datapath',
        'hidden': 16, 'weight_bits': bits, 'weight_fraction_bits': fraction,
        'accumulator_bits': accumulator_bits, 'cache_bits': cache_bits,
        'cache_rows': args.cache_rows, 'cached_neurons': list(range(args.cache_rows)),
        'uncached_neurons': list(range(args.cache_rows, 16)), 'cache_interval_bounds': rows,
        'cache_stores': 'floor((Wc*context + 64*Bh + ROUND_BIAS)/2**WEIGHT_FRACTION)',
        'cache_read_restores_raw_scale_by_left_shift': fraction,
        'raw_decoder_wx_wp_and_act_rounding_unchanged': True,
        'uncached_decoder_rows_keep_bh_position_wc_mac': True,
        'cache_clipping': False, 'original_prompt_and_decoder_banks_preserved': True,
        'cache_invalidated_on_reset_clear_or_accepted_input': True,
        'projection_startup_cycles_static': startup, 'input_token_cycles_static': 178,
        'first_output_after_new_context_cycles_static': 498,
        'steady_output_token_cycles_static': 498 - startup,
        'repeated_generation_without_new_input_first_cycles_static': 498 - startup,
        'core_sha256': sha(target / 'chat_lm.v'), 'rom_sha256': sha(target / 'model/weights.v'),
        'weights_sha256': sha(target / 'model/weights.json'),
        'source_sha256': protected, 'generator_sources_sha256': helper_sha,
        'area_algebra_rtl_and_native_proofs_pending': True,
    }
    (out / 'architecture.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(json.dumps(metadata, indent=2))


if __name__ == '__main__':
    main()
