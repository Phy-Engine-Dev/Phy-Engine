#!/usr/bin/env python3
"""Fuse output bias and argmax into the shared fixed-CSD carry-chain cycles.

This keeps every coefficient and signed microterm from the routed parent.
The first term starts from output bias and the last term compares the completed
sum. Existing candidate and release directories are never overwritten.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from generate_fast_output_core import factor_embedding
from generate_routed_micro_core import compile_core as compile_routed
from generate_residual_micro_core import compile_core as compile_residual


def compile_core(weights, residual_init_folded=False, factor_embedding_lookup=False):
    if weights.get('decoder') == 'conditional_previous_character_and_reply_position':
        raise ValueError('The fused micro candidate currently supports plain recurrent models')
    source, info = (compile_residual if residual_init_folded else compile_routed)(weights)
    if factor_embedding_lookup:
        declaration = 'reg signed [ACC_BITS-1:0] accumulator,best_score,embedding_sum,output_bias;'
        assert source.count(declaration) == 1, 'The parent accumulator declarations changed'
        source = source.replace(declaration,
            'reg signed [ACC_BITS-1:0] accumulator,best_score;\n'
            'reg signed [ACC_BITS-1:0] embedding_sum,output_bias;')
        source = factor_embedding(source, weights, info)
    if residual_init_folded:
        old = 'wire [ACC_BITS-1:0] adder_a=(state==INIT)?embedding_sum:accumulator;'
        assert source.count(old) == 1, 'The residual INIT carry input changed'
        source = source.replace(old,
            'wire [ACC_BITS-1:0] adder_a=(state==INIT)?embedding_sum:'
            '((state==OUT_MAC && term_index==0)?output_bias:accumulator);')
    else:
        marker = 'wire [ACC_BITS-1:0] adder_b='
        assert source.count(marker) == 1, 'The parent carry-chain structure changed'
        source = source.replace(marker,
            'wire [ACC_BITS-1:0] adder_a=(state==OUT_MAC && term_index==0)?output_bias:accumulator;\n'
            + marker)
        assert source.count('accumulator[bit_index]') == 3
        source = source.replace('accumulator[bit_index]', 'adder_a[bit_index]')
    old = 'wire better=logit_token==0 || accumulator>best_score;integer j;'
    assert source.count(old) == 1, 'The parent strict argmax comparison changed'
    source = source.replace(old,
        'wire better=logit_token==0 || $signed(accumulated)>best_score;integer j;')
    bias = 'OUT_BIAS:begin accumulator<=output_bias;term_index<=0;state<=OUT_MAC;end\n'
    assert source.count(bias) == 1, 'The parent output-bias state changed'
    source = source.replace(bias, '')
    start = source.index('OUT_MAC:begin accumulator<=accumulated;if(last_term)state<=OUT_CHECK;')
    end = source.index('\nWAIT_OUT:', start)
    assert 'OUT_CHECK:begin' in source[start:end]
    fused = [
        'OUT_MAC:begin accumulator<=accumulated;if(last_term)begin',
        'if(better)begin best_score<=accumulated;best_token<=logit_token;end',
        "if(logit_token==28)begin output_token<=(reply_count>=MAX_REPLY-1)?5'd28:(better?logit_token:best_token);output_valid<=1;state<=WAIT_OUT;end",
        "else begin logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;term_index<=0;end",
        "end else term_index<=term_index+1'b1;end",
    ]
    source = source[:start] + '\n'.join(fused) + source[end:]
    assert source.count('state<=OUT_BIAS;') == 2
    source = source.replace('state<=OUT_BIAS;', 'term_index<=0;state<=OUT_MAC;')
    old_output = info['output_logit_cycles']
    output_cycles = sum(max(1, count) for count in info['role_microterms']['o'].values())
    assert old_output - output_cycles == 56
    info.update(kind='fixed CSD carry chain with fused output bias and final-term argmax',
                fused_output_bias=True, fused_output_argmax=True,
                residual_initializer_folded=residual_init_folded,
                factored_embedding=factor_embedding_lookup,
                output_logit_cycles=output_cycles,
                first_reply_compute_cycles=output_cycles,
                reply_token_interval_cycles_without_backpressure=info['input_compute_cycles'] + output_cycles + 1,
                saved_clocks_per_output_token=56,
                validation_status='Unverified isolated candidate; independent RTL and full SAV acceptance required')
    return source, info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--residual-init-folded', action='store_true')
    parser.add_argument('--factor-embedding', action='store_true')
    args = parser.parse_args()
    weights = json.loads(args.weights.read_text())
    source, info = compile_core(weights, args.residual_init_folded, args.factor_embedding)
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError('Preserve frozen candidate source directories')
    output.mkdir(parents=True)
    (output / 'chat_lm.v').write_text(source)
    (output / 'weights.json').write_bytes(args.weights.read_bytes())
    base = args.repo.resolve() / 'test/0035.chat_llm'
    top = (base / 'chat_top.v').read_text().replace('`include "model/weights.v"\n', '')
    for name in ('chat_byte_input.v', 'chat_byte_terminal.v'):
        top = top.replace('`include "' + name + '"',
                          '`include "' + os.path.relpath(base / name, output) + '"')
    (output / 'chat_top.v').write_text(top)
    info['weights_sha256'] = hashlib.sha256(args.weights.read_bytes()).hexdigest()
    info['core_sha256'] = hashlib.sha256(source.encode()).hexdigest()
    (output / 'architecture.json').write_text(json.dumps(info, indent=2) + '\n')
    print(json.dumps(info, indent=2))


if __name__ == '__main__':
    main()
