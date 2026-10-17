#!/usr/bin/env python3
"""Export two exact signed coefficients from one shared ROM pair address."""
import argparse
import hashlib
import json
from pathlib import Path


def ordered_words(w):
    h = w['hidden']
    assert h == 16 and w['weight_bits'] in (5, 6)
    assert w['decoder'] == 'conditional_previous_character_and_reply_position'
    assert w['independent_context_projection']
    values = [v for row in w['wx'] for v in row]
    values += [w['wh'][s][d] for d in range(h) for s in range(h)]
    values += w['bh']
    values += [w['wo'][s][t] if t not in (27, 29) else 0
               for t in range(30) for s in range(h)]
    values += [v if t not in (27, 29) else 0 for t, v in enumerate(w['bo'])]
    values += [w['wp'][b][d] for d in range(h) for b in range(6)]
    values += [w['wc'][s][d] for d in range(h) for s in range(h)]
    return values


def compile_rom(w, low_bits=3):
    values = ordered_words(w)
    bits = w['weight_bits']
    ab = (len(values) - 1).bit_length()
    assert ab == 11 and 1 <= low_bits < ab - 1
    assert all(type(v) is int and -(1 << (bits-1)) <= v < (1 << (bits-1)) for v in values)
    mask = (1 << bits) - 1
    padded = values + [0] * ((1 << ab) - len(values))
    packed = [(padded[a] & mask) | ((padded[a+1] & mask) << bits)
              for a in range(0, len(padded), 2)]
    pair_ab, lb, ub = ab - 1, 1 << low_bits, ab - 1 - low_bits
    pattern_mask = (1 << lb) - 1
    patterns, groups = {}, []
    for bit in range(2 * bits):
        selections = {}
        for block in range(1 << ub):
            p = sum(((packed[block*lb+i] >> bit) & 1) << i for i in range(lb))
            if p == 0:
                continue
            canonical = min(p, p ^ pattern_mask)
            inverse = canonical != p
            if canonical and canonical not in patterns:
                patterns[canonical] = len(patterns)
            expr = f'pattern_{patterns[canonical]}' if canonical else "1'b0"
            if inverse:
                expr = '(low_valid && ~' + expr + ')'
            selections.setdefault(expr, []).append(block)
        groups.append(selections)
    lines = ['// Exact paired coefficient ROM; no numeric approximation.',
             f'module chat_lm_weights_pair(input wire [{pair_ab-1}:0] pair_address,',
             f' output wire signed [{bits-1}:0] weight_even, weight_odd);',
             f'reg [{2*bits-1}:0] packed_weights;',
             f'assign weight_even=packed_weights[{bits-1}:0];',
             f'assign weight_odd=packed_weights[{2*bits-1}:{bits}];',
             'reg low_valid;',
             f'always @* begin low_valid=0;case(pair_address[{low_bits-1}:0])',
             ','.join(f"{low_bits}'d{i}" for i in range(lb)) + ':low_valid=1;',
             'default:begin end endcase end']
    for p, index in patterns.items():
        lines += [f'reg pattern_{index};',
                  f'always @* begin pattern_{index}=0;case(pair_address[{low_bits-1}:0])',
                  ','.join(f"{low_bits}'d{i}" for i in range(lb) if (p >> i) & 1)
                  + f':pattern_{index}=1;', 'default:begin end endcase end']
    for bit, selections in enumerate(groups):
        lines.append(f'always @* begin packed_weights[{bit}]=0;case(pair_address[{pair_ab-1}:{low_bits}])')
        for expr, blocks in selections.items():
            lines.append(','.join(f"{ub}'d{i}" for i in blocks) + f':packed_weights[{bit}]={expr};')
        lines.append('default:begin end endcase end')
    lines += ['endmodule', '']
    metadata = dict(kind='Exact shared paired coefficient ROM', hidden=16,
                    weight_bits=bits, logical_words=len(values), padded_words=len(padded),
                    pair_address_bits=pair_ab, paired_words=len(packed), low_pair_address_bits=low_bits,
                    shared_patterns=len(patterns), plane_pattern_groups=[len(g) for g in groups],
                    coefficient_values_unchanged=True, unknown_pair_address_default_zero=True,
                    unreachable_control_words_zero=34)
    return '\n'.join(lines), metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--low-bits', type=int, default=3)
    args = parser.parse_args()
    sidecar = args.output.with_name(args.output.name + '.pair.json')
    if args.output.exists() or sidecar.exists():
        raise FileExistsError('Preserve all earlier ROMs and metadata')
    source, metadata = compile_rom(json.loads(args.weights.read_text()), args.low_bits)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(source)
    metadata.update(weights_sha256=hashlib.sha256(args.weights.read_bytes()).hexdigest(),
                    rom_sha256=hashlib.sha256(source.encode()).hexdigest())
    sidecar.write_text(json.dumps(metadata, indent=2) + '\n')
    print(json.dumps(metadata, indent=2))


if __name__ == '__main__':
    main()
