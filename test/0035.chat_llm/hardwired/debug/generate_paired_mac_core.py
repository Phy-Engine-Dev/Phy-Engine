#!/usr/bin/env python3
"""Stage a two-product conditional serial core with one exact paired ROM.

This is an isolated synthesis experiment. Each MAC consumes adjacent original
coefficients and carries the same signed sum at the original accumulator width.
Model values and the conditional context/position semantics are unchanged.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from generate_conditional_round2_core import static_bias


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_once(source, before, after):
    assert source.count(before) == 1, before
    return source.replace(before, after)


def compile_core(source, weights=None, fuse_bias=False):
    assert 'completed_accumulator = accumulator + product;' in source
    source = replace_once(source,
        '    wire signed [WEIGHT_BITS-1:0] weight;\n'
        '    wire signed [6:0] mac_hidden = (CONDITIONAL && state == OUT_MAC) ? hidden_next[index] : hidden[index];\n'
        '    wire signed [WEIGHT_BITS+6:0] product = weight * mac_hidden;',
        '''    wire signed [WEIGHT_BITS-1:0] weight_even, weight_odd;
    reg signed [WEIGHT_BITS-1:0] weight;
    wire [INDEX_BITS-1:0] odd_index = index | 1'b1;
    wire signed [6:0] mac_hidden_even = (CONDITIONAL && state == OUT_MAC) ? hidden_next[index] : hidden[index];
    wire signed [6:0] mac_hidden_odd = (CONDITIONAL && state == OUT_MAC) ? hidden_next[odd_index] : hidden[odd_index];
    wire signed [WEIGHT_BITS+6:0] product_even = weight_even * mac_hidden_even;
    wire signed [WEIGHT_BITS+6:0] product_odd = weight_odd * mac_hidden_odd;
    always @* begin
        weight = 0;
        case (address[0])
            1'b0: weight = weight_even;
            1'b1: weight = weight_odd;
            default: begin end
        endcase
    end''')
    source = replace_once(source,
        '    wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product;',
        '    wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product_even + product_odd;')
    source = replace_once(source,
        '    chat_lm_weights weights(.address(address), .value(weight));',
        '    chat_lm_weights_pair weights(.pair_address(address[ADDRESS_BITS-1:1]), .weight_even(weight_even), .weight_odd(weight_odd));')
    source = replace_once(source,
        '''                MAC: begin
                    accumulator <= accumulator + product;
                    if (index == HIDDEN-1) state <= ACT;
                    else index <= index + 1'b1;
                end''',
        '''                MAC: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-2) state <= ACT;
                    else index <= index + 2;
                end''')
    source = replace_once(source,
        '''                OUT_MAC: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-1) begin''',
        '''                OUT_MAC: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-2) begin''')
    source = replace_once(source,
        '''                    end else index <= index + 1'b1;
                end
                WAIT_OUT:''',
        '''                    end else index <= index + 2;
                end
                WAIT_OUT:''')
    source = source.replace('// All neurons and vocabulary logits share one multiply/accumulate datapath.',
        '// All neurons and vocabulary logits share two signed products and one paired coefficient ROM.')
    source = source.replace('// One ROM address port is reused for all recurrent and output weights.',
        '// One paired ROM address reads adjacent original coefficients; MAC indices remain even.')
    assert 'product;' not in source and 'index == HIDDEN-1' not in source
    if fuse_bias:
        source = replace_once(source,
            'completed_accumulator = accumulator + product_even + product_odd;',
            'completed_accumulator = accumulator + product;')
        source = static_bias(source, weights)
        source = replace_once(source,
            'completed_accumulator = adder_a + product;',
            'completed_accumulator = adder_a + product_even + product_odd;')
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--paired-rom', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fuse-output-bias', action='store_true')
    args=parser.parse_args()
    base, paired, out=(path.resolve() for path in (args.baseline,args.paired_rom,args.output))
    if out.exists():
        raise FileExistsError('Preserve all earlier candidates and released sources')
    w=json.loads((base/'model/weights.json').read_text())
    assert w['hidden']==16
    assert (w['weight_bits'],w['weight_fraction_bits']) in ((5,4),(6,5))
    assert len(w['wp']) == 6 and len(w['wc']) == 16
    assert w.get('independent_context_projection')
    source=(base/'chat_lm.v').read_text()
    for name,value in (('WEIGHT_BITS',w['weight_bits']),('WEIGHT_FRACTION',w['weight_fraction_bits'])):
        assert int(re.search(r'parameter integer '+name+r' = (\d+)',source)[1])==value
    frozen={str(path):sha(path) for path in (base/'chat_lm.v',base/'model/weights.json',base/'model/weights.v',paired)}
    target=out/'test/0035.chat_llm'
    (target/'model').mkdir(parents=True)
    for name in ('chat_byte_input.v','chat_byte_input_tb.v','chat_byte_terminal.v',
        'chat_byte_terminal_tb.v','chat_lm_tb.v','chat_top.v','chat_top_tb.v',
        'run_rtl_tests.py','train_model.py','byte_terminal_reference.py','validate_chat.py'):
        shutil.copy2(base/name,target/name)
    for name in ('weights.json','test_vectors.json','test_vectors.vh','corpus.tsv'):
        shutil.copy2(base/'model'/name,target/'model'/name)
    shutil.copy2(base/'model/weights.v',target/'model/original-weights.v')
    shutil.copy2(paired,target/'model/weights.v')
    (target/'chat_lm.v').write_text(compile_core(source, w, args.fuse_output_bias))
    assert all(sha(Path(path))==value for path,value in frozen.items())
    metadata={'kind':'Exact dense H16 two-product conditional serial experiment',
        'weight_bits':w['weight_bits'],'weight_fraction_bits':w['weight_fraction_bits'],
        'accumulator_bits':w['weight_bits']+11,
        'input_token_cycles_static':178,'output_token_interval_cycles_static':498 if args.fuse_output_bias else 526,
        'fused_output_bias':args.fuse_output_bias,
        'paired_rom_single_address_port':True,'paired_rom_words':1024,
        'all_original_2048_padded_coefficients_preserved':True,
        'area_and_correctness_pending':True,'source_sha256':frozen,
        'core_sha256':sha(target/'chat_lm.v'),'paired_rom_sha256':sha(target/'model/weights.v')}
    (out/'architecture.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(json.dumps(metadata,indent=2))


if __name__=='__main__':
    main()
