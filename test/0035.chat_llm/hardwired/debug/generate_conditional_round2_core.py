#!/usr/bin/env python3
"""Stage dense H16 Q4/Q5 conditional serial cores without changing the release.

The rescale mode doubles every integer coefficient and its scale. Signed
prefixes and logits double; Q6 state, rounding, argmax and replies are exact.
Future learned odd Q5 coefficients require a fresh actual full-SAV count.
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import re
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_serial_fused_core import compile_core as fuse_argmax
from model_contract import validate_model


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doubled(weights):
    result = copy.deepcopy(weights)
    for name in ('wx', 'wh', 'wc', 'wo', 'wp'):
        result[name] = [[2 * value for value in row] for row in weights[name]]
    for name in ('bh', 'bo'):
        result[name] = [2 * value for value in weights[name]]
    result.update(weight_bits=6, learned_weight_bits=6, effective_weight_bits=6,
                  weight_fraction_bits=5, weight_scale=32,
                  exact_initial_integer_rescale_factor=2)
    result.pop('fixed_residual_diagonal', None)
    return result


def static_bias(source, weights):
    bits = weights['weight_bits']
    marker = 'wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product;'
    assert source.count(marker) == 1
    lines = ['reg signed [WEIGHT_BITS-1:0] output_bias_weight;',
             "    wire signed [ACC_BITS-1:0] output_bias = {{(ACC_BITS-WEIGHT_BITS-6){output_bias_weight[WEIGHT_BITS-1]}}, output_bias_weight, 6'b0};",
             '    wire signed [ACC_BITS-1:0] adder_a = (state == OUT_MAC && index == 0) ? output_bias : accumulator;',
             '    wire signed [ACC_BITS-1:0] completed_accumulator = adder_a + product;',
             '    always @* begin output_bias_weight=0;case(logit_token)']
    for token, value in enumerate(weights['bo']):
        if value:
            constant = (f"-{bits}'sd{-value}") if value < 0 else (f"{bits}'sd{value}")
            lines.append(f"        5'd{token}:output_bias_weight={constant};")
    lines.append('        default:begin end endcase end')
    source = source.replace(marker, '\n'.join(lines))
    block = '''                OUT_BIAS: begin
                    accumulator <= biased_weight;
                    index <= 0;
                    state <= OUT_MAC;
                end
'''
    assert source.count(block) == 1
    source = source.replace(block, '')
    assert source.count('else state <= OUT_BIAS;') == 1
    source = source.replace('else state <= OUT_BIAS;', 'else begin index <= 0; state <= OUT_MAC; end')
    assert source.count('state <= OUT_BIAS;') == 2
    source = source.replace('state <= OUT_BIAS;', 'index <= 0; state <= OUT_MAC;')
    line = '            OUT_BIAS: address = BO_BASE + logit_token;\n'
    assert source.count(line) == 1
    return source.replace(line, '')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--source-core', type=Path, required=True)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--rescale-to-q5', action='store_true')
    parser.add_argument('--fuse-output-bias', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    base, original, weights_file, output = (path.resolve() for path in
                                            (args.baseline, args.source_core, args.weights, args.output))
    if output.exists():
        raise FileExistsError('Preserve all live and released candidates')
    before = {str(path): sha(path) for path in (original, weights_file, base / 'chat_lm.v',
                                               base / 'model/weights.json', base / 'model/weights.v')}
    weights = json.loads(weights_file.read_text())
    if args.rescale_to_q5:
        assert weights['weight_bits'] == 5 and weights['weight_fraction_bits'] == 4
        weights = doubled(weights)
    contract = validate_model(weights)
    assert contract['hidden'] == 16 and contract['conditional_decoder']
    assert (weights['weight_bits'], weights['weight_fraction_bits']) in ((5, 4), (6, 5))
    source = fuse_argmax(original.read_text())
    for parameter, value in (('WEIGHT_BITS', weights['weight_bits']),
                             ('WEIGHT_FRACTION', weights['weight_fraction_bits'])):
        source, count = re.subn(r'(parameter integer ' + parameter + r' = )\d+(,)',
                               lambda match: match[1] + str(value) + match[2], source)
        assert count == 1
    if args.fuse_output_bias:
        source = static_bias(source, weights)
    target = output / 'test/0035.chat_llm'
    (target / 'model').mkdir(parents=True)
    names = ('chat_byte_input.v', 'chat_byte_input_tb.v', 'chat_byte_terminal.v',
             'chat_byte_terminal_tb.v', 'chat_lm_tb.v', 'chat_top.v', 'chat_top_tb.v',
             'run_rtl_tests.py', 'train_model.py', 'byte_terminal_reference.py', 'validate_chat.py')
    for name in names:
        shutil.copy2(base / name, target / name)
    for name in ('test_vectors.json', 'test_vectors.vh', 'corpus.tsv'):
        shutil.copy2(base / 'model' / name, target / 'model' / name)
    (target / 'chat_lm.v').write_text(source)
    (target / 'model/weights.json').write_text(json.dumps(weights, indent=2) + '\n')
    spec = importlib.util.spec_from_file_location('independent_integer_spec', base / 'train_model.py')
    reference = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reference)
    values = reference.export_verilog(weights, target / 'model')
    vectors, calls = [], ['// Independent exact integer vectors for this frozen round2 model.']
    for vector in json.loads((base / 'model/test_vectors.json').read_text()):
        prompt = vector['prompt']
        reply = reference.hardware_reply(weights, prompt)
        inputs = reference.encode(prompt) + [reference.SEP]
        vectors.append({'prompt': prompt, 'input_tokens': inputs,
                        'output_tokens': reply['tokens'], 'text': reply['text'],
                        'intrinsic_eos': reply['natural_terminated'],
                        'hardware_forced_eos': reply['forced_by_length']})
        calls += ['clear_model;', '// ' + prompt]
        calls += [f"feed(5'd{token});" for token in inputs]
        calls += ['begin_generation;']
        calls += [f"expect_token(5'd{token});" for token in reply['tokens']]
        calls += ['finish_generation;']
    (target / 'model/test_vectors.json').write_text(json.dumps(vectors, indent=2) + '\n')
    (target / 'model/test_vectors.vh').write_text('\n'.join(calls) + '\n')
    architecture = {'kind': 'Dense H16 conditional warm-start serial synthesis candidate',
                    'model_contract': contract, 'weight_bits': weights['weight_bits'],
                    'weight_fraction_bits': weights['weight_fraction_bits'],
                    'accumulator_bits': weights['weight_bits'] + 5 + 6,
                    'source_model_sha256': before[str(weights_file)],
                    'weights_sha256': sha(target / 'model/weights.json'),
                    'core_sha256': sha(target / 'chat_lm.v'),
                    'rom_sha256': sha(target / 'model/weights.v'), 'rom_words': len(values),
                    'unreachable_zero_output_control_words': 34,
                    'fused_output_argmax': True, 'fused_output_bias': args.fuse_output_bias,
                    'exact_initial_rescale': args.rescale_to_q5,
                    'input_token_cycles': 306,
                    'output_token_interval_cycles': 850 if args.fuse_output_bias else 878,
                    'final_learned_odd_q5_values_require_new_area_and_equivalence': True}
    (target / 'model/metadata.json').write_text(json.dumps(architecture, indent=2) + '\n')
    (output / 'architecture.json').write_text(json.dumps(architecture, indent=2) + '\n')
    after = {name: sha(Path(name)) for name in before}
    assert before == after, 'Input/release changed during isolated staging'
    manifest = {'inputs_sha256': before,
                'sources_sha256': {str(path.relative_to(output)): sha(path)
                                   for path in sorted(target.rglob('*')) if path.is_file()}}
    (output / 'source-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(architecture, indent=2))


if __name__ == '__main__':
    main()
