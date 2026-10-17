#!/usr/bin/env python3
"""Lossless model-format regression; run in the SSH Linux 16 GiB no-swap cgroup."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model_contract import CONDITIONAL, validate_model
from generate_micro_core import compile_core


def model():
    return dict(hidden=2, weight_bits=3, learned_weight_bits=3,
                effective_weight_bits=4, weight_fraction_bits=2,
                weight_scale=4, hidden_scale=64,
                fixed_residual_diagonal=4,
                decoder='plain_recurrent_character_language_model',
                wx=[[0, 0] for _ in range(30)], wh=[[4, -4], [3, 4]],
                bh=[0, 0], wo=[[0] * 30 for _ in range(2)], bo=[0] * 30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases = []

    def rejected(name, change):
        candidate = model()
        change(candidate)
        try:
            validate_model(candidate)
        except (ValueError, KeyError) as error:
            cases.append(dict(name=name, rejected=True, reason=str(error)))
        else:
            raise AssertionError(f'{name} silently accepted a corrupt model')

    base = model()
    contract = validate_model(base)
    assert contract['learned_weight_bits'] == 3 and contract['effective_weight_bits'] == 4
    assert contract['coefficient_max'] == 4 and contract['coefficient_min'] == -4
    source, info = compile_core(base)
    assert info['operand_bits'] == 9  # -64 << 2 fits, with no unnecessary extra bit.
    assert info['integer_model_contract'] == contract
    cases.append(dict(name='signed residual +4 remains exact', passed=True))

    fractional_residual = copy.deepcopy(base)
    fractional_residual.update(fixed_residual_diagonal=3, effective_weight_bits=3)
    for index in range(fractional_residual['hidden']):
        fractional_residual['wh'][index][index] = 3
    fractional_contract = validate_model(fractional_residual)
    assert fractional_contract['fixed_residual_diagonal'] == 3
    assert fractional_contract['learned_weight_bits'] == fractional_contract['effective_weight_bits'] == 3
    _, fractional_info = compile_core(fractional_residual)
    assert fractional_info['integer_model_contract'] == fractional_contract
    cases.append(dict(name='signed residual +3 uses actual three-bit precision', passed=True))

    conditional = copy.deepcopy(base)
    conditional.update(decoder=CONDITIONAL, weight_bits=4, learned_weight_bits=4,
                       fixed_residual_diagonal=0, wc=[[0, 0], [0, 0]],
                       wp=[[4, 0]] + [[0, 0] for _ in range(5)])
    conditional_source, conditional_info = compile_core(conditional)
    assert conditional_info['operand_bits'] == 10  # Positive +256 needs 10 signed bits.
    assert "10'sd256" in conditional_source
    cases.append(dict(name='positive position term +256 stays positive', passed=True))

    rejected('effective precision truncates residual', lambda w: w.update(effective_weight_bits=3))
    rejected('mismatched fixed diagonal', lambda w: w['wh'][0].__setitem__(0, 3))
    rejected('learned off diagonal exceeds precision', lambda w: w['wh'][0].__setitem__(1, 4))
    rejected('boolean coefficient', lambda w: w['wo'][0].__setitem__(0, True))
    rejected('floating point coefficient', lambda w: w['wx'][0].__setitem__(0, .5))
    rejected('short row', lambda w: w['wx'][0].pop())
    rejected('short vector', lambda w: w['bo'].pop())
    rejected('missing conditional tensor', lambda w: w.update(decoder=CONDITIONAL))
    rejected('unknown decoder', lambda w: w.update(decoder='conditional_typo'))
    rejected('invalid scale', lambda w: w.update(weight_scale=8))
    rejected('invalid fraction', lambda w: w.update(weight_fraction_bits=0))
    rejected('invalid hidden scale', lambda w: w.update(hidden_scale=128))
    paths = [Path(__file__).resolve(), Path(__file__).resolve().parents[1] / 'model_contract.py',
             Path(__file__).resolve().parents[1] / 'generate_micro_core.py']
    report = dict(passed=True, cases=cases,
                  source_sha256=hashlib.sha256(source.encode()).hexdigest(),
                  conditional_source_sha256=hashlib.sha256(conditional_source.encode()).hexdigest(),
                  scripts_sha256={str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(dict(passed=True, cases=len(cases), output=str(args.output))))


if __name__ == '__main__':
    main()
