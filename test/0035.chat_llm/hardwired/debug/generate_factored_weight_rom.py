#!/usr/bin/env python3
"""Factor exact constant ROM words into shared Boolean bitplane patterns.

No values are quantized or removed. Identical/complement 16-entry patterns
share a lower-address lookup before block selection. Explicit case defaults
retain zero for unknown addresses at RTL, as in the original word ROM.
"""
import argparse
import hashlib
import json
from pathlib import Path


def words(weights):
    h = weights['hidden']
    result = ([value for row in weights['wx'] for value in row]
              + [weights['wh'][i][j] for j in range(h) for i in range(h)]
              + weights['bh']
              + [0 if token in (27, 29) else weights['wo'][i][token]
                 for token in range(30) for i in range(h)]
              + [0 if token in (27, 29) else value for token, value in enumerate(weights['bo'])]
              + [weights['wp'][bit][j] for j in range(h) for bit in range(6)]
              + [weights['wc'][i][j] for j in range(h) for i in range(h)])
    return result


def compile_rom(weights, low_bits=4):
    data = words(weights)
    bits = weights['weight_bits']
    address_bits = (len(data) - 1).bit_length()
    assert 1 <= low_bits < address_bits
    mask = (1 << bits) - 1
    assert all(type(value) is int and -(1 << (bits - 1)) <= value < (1 << (bits - 1)) for value in data)
    raw = [value & mask for value in data] + [0] * ((1 << address_bits) - len(data))
    lower_count = 1 << low_bits
    upper_bits = address_bits - low_bits
    pattern_mask = (1 << lower_count) - 1
    patterns, groups = {}, []
    for bit in range(bits):
        selected = {}
        for block in range(1 << upper_bits):
            pattern = sum(((raw[block * lower_count + index] >> bit) & 1) << index
                          for index in range(lower_count))
            if not pattern:
                continue
            canonical = min(pattern, pattern ^ pattern_mask)
            inverted = pattern != canonical
            if canonical and canonical not in patterns:
                patterns[canonical] = len(patterns)
            expression = (f'pattern_{patterns[canonical]}' if canonical else "1'b0")
            if inverted:
                expression = '(low_valid && ~' + expression + ')'
            selected.setdefault(expression, []).append(block)
        groups.append(selected)
    lines = ['// Exact factored coefficient ROM; all original signed words retained.',
             f'module chat_lm_weights(input wire [{address_bits - 1}:0] address, output reg signed [{bits - 1}:0] value);',
             'reg low_valid;', f'always @* begin low_valid=0;case(address[{low_bits - 1}:0])',
             ','.join(f"{low_bits}'d{value}" for value in range(lower_count)) + ':low_valid=1;',
             'default:begin end endcase end']
    for pattern, index in patterns.items():
        lines += [f'reg pattern_{index};',
                  f'always @* begin pattern_{index}=0;case(address[{low_bits - 1}:0])']
        ones = [value for value in range(lower_count) if pattern & (1 << value)]
        lines.append(','.join(f"{low_bits}'d{value}" for value in ones) + f':pattern_{index}=1;')
        lines.append('default:begin end endcase end')
    for bit, selected in enumerate(groups):
        lines.append(f'always @* begin value[{bit}]=0;case(address[{address_bits - 1}:{low_bits}])')
        for expression, blocks in selected.items():
            lines.append(','.join(f"{upper_bits}'d{value}" for value in blocks) + f':value[{bit}]={expression};')
        lines.append('default:begin end endcase end')
    lines += ['endmodule', '']
    info = {'kind': 'Exact shared Boolean bitplane coefficient ROM', 'weight_bits': bits,
            'logical_words': len(data), 'padded_words': len(raw), 'low_address_bits': low_bits,
            'shared_patterns': len(patterns), 'plane_pattern_groups': [len(group) for group in groups],
            'coefficient_values_unchanged': True, 'unused_control_words_zero': 34,
            'unknown_address_rtl_default_zero': True}
    return '\n'.join(lines), info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--low-bits', type=int, default=4)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Preserve original ROM and earlier factor candidates')
    source, info = compile_rom(json.loads(args.weights.read_text()), args.low_bits)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(source)
    info.update(weights_sha256=hashlib.sha256(args.weights.read_bytes()).hexdigest(),
                rom_sha256=hashlib.sha256(source.encode()).hexdigest())
    metadata = args.output.with_name(args.output.name + '.factor.json')
    if metadata.exists():
        raise FileExistsError('Preserve earlier factor metadata')
    metadata.write_text(json.dumps(info, indent=2) + '\n')
    print(json.dumps(info, indent=2))


if __name__ == '__main__':
    main()
