#!/usr/bin/env python3
"""Stage a conservative faster derivative of the accepted serial chat model.

The default moves argmax into the final output MAC edge. Its single weight-ROM
port retains the separate bias cycle. The optional constant BO lookup removes
that bias cycle through a second, fixed connection path. Accepted weights,
core and package are read without modification; each variant is frozen alone.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_core(source, weights=None, fuse_output_bias=False):
    better = 'wire better = logit_token == 0 || accumulator > best_score;'
    assert source.count(better) == 1, 'The accepted argmax expression changed'
    source = source.replace(better,
        'wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product;\n'
        '    wire better = logit_token == 0 || completed_accumulator > best_score;')
    start = source.index('                OUT_MAC: begin\n')
    end = source.index('                WAIT_OUT: begin\n', start)
    expected = 'if (index == HIDDEN-1) state <= OUT_CHECK;'
    assert source[start:end].count(expected) == 1
    assert source[start:end].count('OUT_CHECK: begin') == 1
    fused = '''                OUT_MAC: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-1) begin
                        if (better) begin
                            best_score <= completed_accumulator;
                            best_token <= logit_token;
                        end
                        if (logit_token == 28) begin
                            // Compare the sum including this final product.
                            // SEP/BOS remain context controls, never reply tokens.
                            output_token <= (reply_count >= MAX_REPLY-1) ? 5'd28 : (better ? logit_token : best_token);
                            output_valid <= 1;
                            state <= WAIT_OUT;
                        end else begin
                            logit_token <= (logit_token == 26) ? 5'd28 : logit_token + 1'b1;
                            state <= OUT_BIAS;
                        end
                    end else index <= index + 1'b1;
                end
'''
    source = source[:start] + fused + source[end:]
    assert 'OUT_CHECK: begin' not in source
    if fuse_output_bias:
        if weights is None:
            raise ValueError('Static output-bias lookup requires the frozen model coefficients')
        shared = 'wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product;'
        assert source.count(shared) == 1
        lookup = [
            'reg signed [WEIGHT_BITS-1:0] output_bias_weight;',
            '    wire signed [ACC_BITS-1:0] output_bias = {{(ACC_BITS-WEIGHT_BITS-6){output_bias_weight[WEIGHT_BITS-1]}}, output_bias_weight, 6\'b0};',
            '    wire signed [ACC_BITS-1:0] adder_a = (state == OUT_MAC && index == 0) ? output_bias : accumulator;',
            '    wire signed [ACC_BITS-1:0] completed_accumulator = adder_a + product;',
            '    always @* begin output_bias_weight=0;case(logit_token)',
        ]
        for token, value in enumerate(weights['bo']):
            assert type(value) is int and -16 <= value <= 15
            if value:
                constant = ("-5'sd" + str(-value)) if value < 0 else ("5'sd" + str(value))
                lookup.append(f"        5'd{token}:output_bias_weight={constant};")
        lookup.append('        default:begin end endcase end')
        source = source.replace(shared, '\n'.join(lookup))
        bias_state = '''                OUT_BIAS: begin
                    accumulator <= biased_weight;
                    index <= 0;
                    state <= OUT_MAC;
                end
'''
        assert source.count(bias_state) == 1, 'The parent output-bias state changed'
        source = source.replace(bias_state, '')
        assert source.count('else state <= OUT_BIAS;') == 1
        source = source.replace('else state <= OUT_BIAS;',
                                'else begin index <= 0; state <= OUT_MAC; end')
        assert source.count('state <= OUT_BIAS;') == 2
        source = source.replace('state <= OUT_BIAS;', 'index <= 0; state <= OUT_MAC;')
        # The physical ROM copy stays byte-identical. Its address port is
        # reserved for the current product; constant BO has its own gates.
        old_address = '            OUT_BIAS: address = BO_BASE + logit_token;\n'
        assert source.count(old_address) == 1
        source = source.replace(old_address, '')
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True,
                        help='Accepted test/0035.chat_llm directory')
    parser.add_argument('--source-core', type=Path,
                        help='Original 906-clock core; use archives/accepted-20261013/chat_lm.v after default promotion')
    parser.add_argument('--output', type=Path, required=True,
                        help='Fresh isolated repository-shaped output directory')
    parser.add_argument('--fuse-output-bias', action='store_true',
                        help='Add a separate constant BO lookup and remove each output-bias clock')
    args = parser.parse_args()
    baseline, output = args.baseline.resolve(), args.output.resolve()
    if output.exists():
        raise FileExistsError('Preserve live and accepted variants')
    files = ['chat_byte_input.v', 'chat_byte_input_tb.v',
             'chat_byte_terminal.v', 'chat_byte_terminal_tb.v',
             'chat_lm.v', 'chat_lm_tb.v', 'chat_top.v', 'chat_top_tb.v',
             'run_rtl_tests.py', 'train_model.py', 'byte_terminal_reference.py',
             'validate_chat.py', 'model/weights.json', 'model/weights.v',
             'model/test_vectors.json', 'model/test_vectors.vh',
             'model/metadata.json', 'model/corpus.tsv']
    frozen = {name: sha(baseline / name) for name in files}
    target = output / 'test/0035.chat_llm'
    (target / 'model').mkdir(parents=True)
    for name in files:
        shutil.copy2(baseline / name, target / name)
    weights = json.loads((target / 'model/weights.json').read_text())
    hidden = weights['hidden']
    assert weights['decoder'] == 'conditional_previous_character_and_reply_position'
    assert hidden == 16 and weights['weight_bits'] == 5 and weights['weight_fraction_bits'] == 4
    original_core = args.source_core.resolve() if args.source_core else baseline / 'chat_lm.v'
    original_core_sha = sha(original_core)
    new_source = compile_core(original_core.read_text(), weights, args.fuse_output_bias)
    (target / 'chat_lm.v').write_text(new_source)
    input_cycles = hidden * (hidden + 3) + 1
    decode_cycles = hidden * (hidden + 6 + 3) + 1
    output_cycles = 28 * (hidden + (0 if args.fuse_output_bias else 1))
    architecture = {'kind': 'Accepted serial model with final-output-MAC argmax fusion',
                    'hidden': hidden, 'preserved_single_weight_rom_port': True,
                    'output_bias_cycle_preserved': not args.fuse_output_bias,
                    'static_output_bias_lookup': args.fuse_output_bias,
                    'fused_output_bias': args.fuse_output_bias, 'fused_output_argmax': True,
                    'output_mac_includes_final_product_in_argmax': True,
                    'weights_sha256': frozen['model/weights.json'],
                    'weight_rom_sha256': frozen['model/weights.v'],
                    'core_sha256': sha(target / 'chat_lm.v'),
                    'input_compute_cycles': input_cycles,
                    'input_token_cycles': input_cycles + 1,
                    'output_logit_cycles': output_cycles,
                    'first_reply_compute_cycles': decode_cycles + output_cycles,
                    'first_reply_valid_static_cycles': decode_cycles + output_cycles + 1,
                    'reply_token_interval_cycles_without_backpressure': decode_cycles + output_cycles + 1,
                    'old_serial_subsequent_token_interval_cycles': 906,
                    'saved_clocks_per_output_token': 56 if args.fuse_output_bias else 28,
                    'validation_status': 'Isolated derivative; independent RTL/SAV acceptance required'}
    assert architecture['reply_token_interval_cycles_without_backpressure'] == (850 if args.fuse_output_bias else 878)
    (output / 'architecture.json').write_text(json.dumps(architecture, indent=2) + '\n')
    changed = [name for name in files if sha(baseline / name) != frozen[name]]
    assert not changed, 'Accepted baseline changed while staging: ' + ','.join(changed)
    receipt = {'baseline_sha256': frozen,
               'original_906_clock_core_sha256': original_core_sha,
               'variant_sha256': {name: sha(target / name) for name in files},
               'only_changed_file': 'chat_lm.v', 'accepted_baseline_unchanged': True,
               'weights_and_rom_byte_identical': True}
    assert all(receipt['variant_sha256'][name] == frozen[name] for name in files if name != 'chat_lm.v')
    assert sha(original_core) == original_core_sha
    (output / 'source-manifest.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'variant_repo': str(output), 'architecture': architecture}, indent=2))


if __name__ == '__main__':
    main()
