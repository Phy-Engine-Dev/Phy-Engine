#!/usr/bin/env python3
"""Fold the fixed identity residual into the recurrent INIT add operation.

The shared carry chain adds embedding plus hidden<<fraction in INIT, instead
of spending one recurrent MAC clock per neuron on a separately routed diagonal.
Bounds retain the full actual Wh coefficients. Measure complete SAV area before
promoting this variant: the new INIT input mux has a real hardware cost.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from generate_hardwired import csd
from generate_routed_micro_core import compile_core as compile_parent
from model_contract import validate_model


def compile_core(weights):
    contract = validate_model(weights)
    if contract['conditional_decoder']:
        raise ValueError('Residual INIT folding currently supports plain recurrent models')
    fraction = contract['weight_fraction_bits']
    if contract['fixed_residual_diagonal'] != 1 << fraction:
        raise ValueError('Residual INIT folding requires the exact fixed identity diagonal')
    source, info = compile_parent(weights)
    hidden = weights['hidden']
    ni = (hidden - 1).bit_length()
    ti = max(3, (info['maximum_row_microterms'] - 1).bit_length())
    rows = {
        'r': {col: [(index, sign, shift) for index in range(hidden) if index != col
                    for sign, shift in csd(weights['wh'][index][col])]
              for col in range(hidden)},
        'o': {col: [(index, sign, shift) for index in range(hidden)
                    for sign, shift in csd(weights['wo'][index][col])]
              for col in list(range(27)) + [28]}}
    max_shift = max([fraction] + [shift for group in rows.values() for terms in group.values()
                                 for _, _, shift in terms])
    si = max(1, max_shift.bit_length())
    start = source.index('always @* begin source_neuron=0;')
    end = source.index('\nalways @(posedge clk', start)
    routing = ['always @* begin source_neuron=0;source_shift=0;source_valid=0;',
               'position_operand=0;subtract_term=0;last_term=1;case(state)',
               f'INIT:begin source_neuron=neuron;source_shift={si}\'d{fraction};source_valid=1;end']
    for role, state, selector, width in (
        ('r', 'MAC', '{neuron,term_index}', ni + ti),
        ('o', 'OUT_MAC', '{logit_token,term_index}', 5 + ti)):
        routing.append(f'{state}:begin case({selector})')
        for col, terms in rows[role].items():
            for term, (index, sign, shift) in enumerate(terms):
                routing.append(f"{width}'d{(col << ti) + term}:begin source_neuron={ni}'d{index};"
                               f"source_shift={si}'d{shift};source_valid=1;subtract_term={int(sign < 0)};"
                               f"last_term={int(term == len(terms) - 1)};end")
        routing.append('default:begin end endcase end')
    routing.append('default:begin end endcase end')
    source = source[:start] + '\n'.join(routing) + source[end:]
    # The existing arithmetic is reused; no separate residual adder is added.
    marker = 'wire [ACC_BITS-1:0] adder_b='
    assert source.count(marker) == 1
    source = source.replace(marker,
        'wire [ACC_BITS-1:0] adder_a=(state==INIT)?embedding_sum:accumulator;\n' + marker)
    source = source.replace('accumulator[bit_index]', 'adder_a[bit_index]')
    init = 'INIT:begin accumulator<=embedding_sum;term_index<=0;'
    assert source.count(init) == 1
    source = source.replace(init, 'INIT:begin accumulator<=accumulated;term_index<=0;')
    # A row with zero off-diagonal edges retains one zero MAC clock. This keeps
    # the same backpressure and state interface and avoids speculative skips.
    enc = sum(2 + max(1, len(terms)) for terms in rows['r'].values()) + 1
    out = sum(2 + max(1, len(terms)) for terms in rows['o'].values())
    info.update(kind='fixed identity residual folded into shared INIT carry chain',
                residual_initializer='embedding plus hidden[neuron] shifted by weight_fraction_bits',
                folded_residual_diagonal=contract['fixed_residual_diagonal'],
                microterm_index_bits=ti,
                maximum_scheduled_row_microterms=max(1, *(len(terms) for group in rows.values()
                                                           for terms in group.values())),
                input_compute_cycles=enc, first_reply_compute_cycles=out,
                reply_token_interval_cycles_without_backpressure=enc + out + 1,
                role_microterms={role: {str(col): len(terms) for col, terms in group.items()}
                                 for role, group in rows.items()},
                prefix_bound_method='Original full-Wh absolute CSD bounds retained after INIT residual folding; covers every reordered prefix.')
    return source, info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    weights = json.loads(args.weights.read_text())
    source, info = compile_core(weights)
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError('Preserve frozen candidate directories')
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
