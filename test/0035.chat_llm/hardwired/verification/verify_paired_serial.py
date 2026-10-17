#!/usr/bin/env python3
"""Independent signed-prefix and protocol proof for two-product serial cores.

The sealed scalar proof supplies only integer reference values and protocol
fixtures. A new edge observer checks both products and every paired transition.
All production sources remain read-only; cap overrides exist only in this TB.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import time

import verify_hardwired as ref
import verify_serial_fused as sealed

SEALED_SHA = '20a7320cba9551a80f08503950e7b051f62d5c747adfdf84a7e4f5e41fb95bb4'


def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new, 1)


def replace_task(text, name, replacement):
    # Some sealed tasks have their endtask on the same line.
    pattern = r'    task ' + name + r'\b.*?endtask'
    result, count = re.subn(pattern, lambda _: replacement, text, count=1, flags=re.S)
    assert count == 1, name
    return result


def make_tb(w, out, fused_bias, vectors, prompts):
    path, generations, acc, _ = sealed.make_tb(w, out, fused_bias, vectors, prompts)
    tb = path.read_text()
    h = w['hidden']
    wb = w['weight_bits']
    cmin, cmax = -(1 << (wb-1)), (1 << (wb-1))-1
    amin, amax = -(1 << (acc-1)), (1 << (acc-1))-1
    first = h * (h // 2 + 9) + 1 + 28 * (h // 2 + (0 if fused_bias else 1)) + 1
    encoder = h * (h // 2 + 3) + 2
    tb = replace_once(tb, f'reg [10:0] rom_address;wire signed [{wb-1}:0] rom_value;',
                      f'reg [9:0] rom_address;wire signed [{wb-1}:0] rom_even,rom_odd;')
    tb = replace_once(tb, 'chat_lm_weights isolated_rom(.address(rom_address),.value(rom_value));',
                      'chat_lm_weights_pair isolated_rom(.pair_address(rom_address),.weight_even(rom_even),.weight_odd(rom_odd));')
    tb = replace_once(tb, 'integer prefix_checks=0,output_rows=0,complete_outputs=0,tie_checks=0;',
                      'integer prefix_checks=0,output_rows=0,complete_outputs=0,tie_checks=0,paired_checks=0,paired_sum_checks=0;')
    tb = replace_once(tb, 'integer row,index_before,state_before,expected_address,expected_weight,base,nextsum,final_index;',
                      'integer row,index_before,state_before,expected_address,expected_weight,base,middle,nextsum,final_index,expected_even,expected_odd;')
    # The scalar address selector remains useful for WX/BH/POSITION/BO.
    # Cap forcing routes actual JSON words for all other states and overrides
    # both output coefficients, rather than only the scalar selected word.
    marker = '    // No pipeline assumption is imported from the production generator.'
    cap = '''    function automatic signed [WB-1:0] cap_coefficient(input integer address);
        begin
            cap_coefficient=coefficient(address);
            if(dut.state==dut.OUT_MAC)cap_coefficient=0;
            else if(dut.state==dut.OUT_BIAS && address==dut.address)cap_coefficient=forced_bias;
        end
    endfunction
    wire signed [WB-1:0] forced_even=cap_coefficient(dut.address & ~1);
    wire signed [WB-1:0] forced_odd=cap_coefficient((dut.address & ~1)+1);
'''
    tb = replace_once(tb, marker, cap + marker)
    tb = replace_once(tb, 'force dut.weight=forced_weight;',
                      'force dut.weight_even=forced_even;force dut.weight_odd=forced_odd;')
    tb = replace_once(tb, 'release dut.weight;' + ('release dut.output_bias_weight;' if fused_bias else '') + 'cap_kind=0;',
                      'release dut.weight_even;release dut.weight_odd;' + ('release dut.output_bias_weight;' if fused_bias else '') + 'cap_kind=0;')
    # Check every original address, and both members of each containing pair.
    tb = replace_task(tb, 'rom_case', '''    task rom_case(input integer address,input signed [31:0] expected);begin
        rom_address=address>>1;#1;
        if($signed(rom_even)!==coefficient((address>>1)*2) || $signed(rom_odd)!==coefficient((address>>1)*2+1) ||
           (address[0]?$signed(rom_odd):$signed(rom_even))!==expected)$fatal(1,"paired ROM address/orientation");
        rom_checks=rom_checks+1;
    end endtask''')
    # Exhaust the original coefficient x Q6 domain in each multiplier,
    # retaining the original modulo-ACC carry tests and scalar bias checks.
    tb = replace_task(tb, 'product_case', '''    task product_case(input signed [31:0] coefficient,input signed [31:0] value,input signed [31:0] acc,input signed [31:0] expected);
        begin dut.state=dut.IDLE;dut.accumulator=acc;force dut.weight=coefficient;
            force dut.weight_even=coefficient;force dut.weight_odd=0;
            force dut.mac_hidden_even=value;force dut.mac_hidden_odd=-64;#1;
            if($signed(dut.product_even)!==coefficient*value || $signed(dut.product_odd)!==0 || $signed(dut.biased_weight)!==coefficient*64 || $signed(dut.completed_accumulator)!==expected)$fatal(1,"even signed product/full carry");
            product_checks=product_checks+1;
            release dut.weight_even;release dut.weight_odd;release dut.mac_hidden_even;release dut.mac_hidden_odd;
            force dut.weight_even=0;force dut.weight_odd=coefficient;
            force dut.mac_hidden_even=63;force dut.mac_hidden_odd=value;#1;
            if($signed(dut.product_even)!==0 || $signed(dut.product_odd)!==coefficient*value || $signed(dut.completed_accumulator)!==expected)$fatal(1,"odd signed product/full carry");
            product_checks=product_checks+1;
            release dut.weight;release dut.weight_even;release dut.weight_odd;release dut.mac_hidden_even;release dut.mac_hidden_odd;#1;
        end
    endtask
    task paired_sum_case(input signed [31:0] c0,input signed [31:0] v0,input signed [31:0] c1,input signed [31:0] v1,input signed [31:0] acc,input signed [31:0] expected);
        begin dut.state=dut.IDLE;dut.accumulator=acc;
            force dut.weight_even=c0;force dut.weight_odd=c1;force dut.mac_hidden_even=v0;force dut.mac_hidden_odd=v1;#1;
            if($signed(dut.product_even)!==c0*v0 || $signed(dut.product_odd)!==c1*v1 || $signed(dut.completed_accumulator)!==expected)$fatal(1,"both signed products/shared carry");
            paired_sum_checks=paired_sum_checks+1;
            release dut.weight_even;release dut.weight_odd;release dut.mac_hidden_even;release dut.mac_hidden_odd;#1;
        end
    endtask''')
    extra = []
    samples = [(a, b) for a in (-64, 0, 63) for b in (-64, 0, 63)]
    samples += [(-64, 63), (63, -64)]
    cases = [(c0, v0, c1, v1, 0) for c0 in range(cmin, cmax+1) for c1 in range(cmin, cmax+1) for v0, v1 in samples]
    cases += [(c0, v0, c1, v1, a) for a in (amin, -1, 0, 1, amax)
              for c0 in (cmin, 0, cmax) for c1 in (cmin, 0, cmax)
              for v0 in (-64, 0, 63) for v1 in (-64, 0, 63)]
    rng = random.Random(0xFA172)
    cases += [(rng.randrange(cmin, cmax+1), rng.randrange(-64, 64), rng.randrange(cmin, cmax+1), rng.randrange(-64, 64), rng.randrange(amin, amax+1)) for _ in range(512)]
    for c0, v0, c1, v1, initial in cases:
        expected = (initial + c0 * v0 + c1 * v1) & ((1 << acc)-1)
        if expected & (1 << (acc-1)):
            expected -= 1 << acc
        extra.append(f'        paired_sum_case({c0},{v0},{c1},{v1},{initial},{expected});')
    tb = replace_once(tb, '        math_end;', '\n'.join(extra) + '\n        math_end;')
    tb = replace_once(tb, '        math_end;', '        math_end;$display("PROGRESS paired math complete");$fflush();')
    tb = replace_once(tb, 'decoder_cases=decoder_cases+1;restart',
                      'decoder_cases=decoder_cases+1;if(decoder_cases%240==0)begin $display("PROGRESS paired decoder cases=%0d",decoder_cases);$fflush();end restart')
    # A separate true phase observer; no production generator is imported.
    checks = '''            if(state_before==dut.MAC || state_before==dut.OUT_MAC)begin
                expected_even=coefficient(expected_address);expected_odd=coefficient(expected_address+1);
                if(cap_kind && state_before==dut.OUT_MAC)begin expected_even=0;expected_odd=0;end
                if(index_before[0] || dut.odd_index!==index_before+1 || dut.weights.pair_address!==(expected_address>>1) ||
                   $signed(dut.weight_even)!==expected_even || $signed(dut.weight_odd)!==expected_odd)$fatal(1,"paired row/index/ROM lane orientation");
            end
'''
    tb = replace_once(tb, '            case(state_before)\n                dut.WX:begin', checks + '            case(state_before)\n                dut.WX:begin')
    mac = '''                dut.MAC:begin base=recurrent_prefix(row,index_before);middle=recurrent_prefix(row,index_before+1);nextsum=recurrent_prefix(row,index_before+2);
                    if($signed(dut.accumulator)!==base || $signed(dut.mac_hidden_even)!==$signed(dut.hidden[index_before]) || $signed(dut.mac_hidden_odd)!==$signed(dut.hidden[index_before+1]) ||
                       $signed(dut.product_even)!==$signed(dut.hidden[index_before])*expected_even || $signed(dut.product_odd)!==$signed(dut.hidden[index_before+1])*expected_odd ||
                       base+$signed(dut.product_even)!==middle || $signed(dut.completed_accumulator)!==nextsum)$fatal(1,"paired recurrent products/serial prefixes");#1;
                    if($signed(dut.accumulator)!==nextsum || dut.state!==((index_before==H-2)?dut.ACT:dut.MAC) || dut.index!==((index_before==H-2)?index_before:index_before+2))$fatal(1,"paired recurrent next prefix/state");
                    prefix_checks=prefix_checks+2;paired_checks=paired_checks+1;end
'''
    tb, count = re.subn(r'                dut.MAC:begin.*?(?=                dut.ACT:begin)', lambda _: mac, tb, count=1, flags=re.S)
    assert count == 1
    tb = replace_once(tb, 'dut.ACT:begin nextsum=clipped(recurrent_prefix(row,H));#1;',
                      f'dut.ACT:begin nextsum=clipped(recurrent_prefix(row,H));if($signed(dut.rounded)!==((recurrent_prefix(row,H)+{1 << (w["weight_fraction_bits"]-1)})>>>FRACTION))$fatal(1,"paired signed rounding");#1;')
    output = '''                dut.OUT_MAC:begin
                    if(!out_active)begin
                        if(!FUSED_BIAS)$fatal(1,"missing original bias phase");
                        out_active=1;logit=0;phase=0;best=-32768;besttok=0;rows_in_output=0;
                    end
                    if(dut.logit_token!==logit || index_before!==phase || phase[0] || logit==27 || logit==29)$fatal(1,"paired output row/index/control token");
                    base=output_prefix(logit,phase);middle=output_prefix(logit,phase+1);nextsum=output_prefix(logit,phase+2);final_index=(phase==H-2);
                    if(!(FUSED_BIAS && phase==0) && $signed(dut.accumulator)!==base)$fatal(1,"paired output incoming prefix");
                    if(FUSED_BIAS && $signed(dut.adder_a)!==base)$fatal(1,"paired static BO carry input");
                    if($signed(dut.mac_hidden_even)!==$signed(dut.hidden_next[phase]) || $signed(dut.mac_hidden_odd)!==$signed(dut.hidden_next[phase+1]) ||
                       $signed(dut.product_even)!==$signed(dut.hidden_next[phase])*expected_even || $signed(dut.product_odd)!==$signed(dut.hidden_next[phase+1])*expected_odd ||
                       base+$signed(dut.product_even)!==middle || $signed(dut.completed_accumulator)!==nextsum)$fatal(1,"paired output products/serial prefixes");
                    if(final_index)begin
                        if(dut.better!==((logit==0 || nextsum>best)?1:0))$fatal(1,"paired strict final argmax");
                        if(logit!=0 && nextsum==best)tie_checks=tie_checks+1;
                        if(logit==0 || nextsum>best)begin best=nextsum;besttok=logit;end
                        rows_in_output=rows_in_output+1;output_rows=output_rows+1;emitted=(dut.reply_count>=63)?28:besttok;
                    end
                    prefix_checks=prefix_checks+2;paired_checks=paired_checks+1;#1;
                    if($signed(dut.accumulator)!==nextsum || $signed(dut.best_score)!==best || dut.best_token!==besttok)$fatal(1,"paired registered sum/best dropped last lane");
                    if(final_index && logit==28)begin
                        if(rows_in_output!=28 || dut.state!==dut.WAIT_OUT || output_valid!==1 || output_token!==emitted)$fatal(1,"paired final argmax/EOS emission");
                        complete_outputs=complete_outputs+1;out_active=0;
                    end else if(final_index)begin
                        logit=(logit==26)?28:logit+1;phase=0;
                        if(output_valid!==0 || dut.logit_token!==logit || dut.state!==(FUSED_BIAS?dut.OUT_MAC:dut.OUT_BIAS) || (FUSED_BIAS && dut.index!==0))$fatal(1,"paired next visible row");
                    end else begin phase=phase+2;if(dut.state!==dut.OUT_MAC || dut.index!==phase || output_valid!==0)$fatal(1,"paired next products");end
                end
'''
    output = output.replace('best=-32768;', f'best={amin};')
    tb, count = re.subn(r'                dut.OUT_MAC:begin\n.*?(?=            endcase\n)', lambda _: output, tb, count=1, flags=re.S)
    assert count == 1
    # An unfused core has no adder_a signal. Guarded constants do not remove
    # unknown hierarchical names at elaboration, so remove that probe entirely.
    if not fused_bias:
        tb = replace_once(tb, '                    if(FUSED_BIAS && $signed(dut.adder_a)!==base)$fatal(1,"paired static BO carry input");\n', '')
    decode = h * (h // 2 + 9) + 1
    offsets = (0, 1, 2, 8, h // 2 - 1, h // 2, h // 2 + 1, decode - 2, decode - 1, decode, decode + 1, first - 1, first, first + 1)
    enc_offsets = (0, 1, 2, h // 2 - 1, h // 2, h // 2 + 1, encoder - 3, encoder - 2)
    aborts = [f'        abort_case({offset},{asynchronous},{int(is_encoder)},{ref.packed(ref.step(w,[0]*h,ref.BOS)[0])});'
              for is_encoder, selected in ((False, offsets), (True, enc_offsets)) for offset in selected for asynchronous in (0, 1)]
    tb, count = re.subn(r'        abort_case\([^\n]+\);\n', '', tb)
    assert count == 44
    tb = replace_once(tb, '        $display("PASS serial_fused ', '\n'.join(aborts) + '\n        $display("PASS paired_serial ')
    tb = replace_once(tb, 'cycles=%0d",rom_checks,product_checks', 'cycles=%0d paired_checks=%0d paired_sum_checks=%0d",rom_checks,product_checks')
    tb = replace_once(tb, 'tie_checks,cycles);$finish;', 'tie_checks,cycles,paired_checks,paired_sum_checks);$finish;')
    path = out / 'paired_serial_tb.v'
    path.write_text(tb)
    return path, generations, acc, first, encoder, len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('weights', 'rom', 'core', 'iverilog-root', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--fused-bias', action='store_true')
    parser.add_argument('--random-vectors', type=int, default=32)
    parser.add_argument('--random-prompts', type=int, default=24)
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args()
    limits = dict(memory_max=int(Path('/sys/fs/cgroup/memory.max').read_text()),
                  memory_swap_max=int(Path('/sys/fs/cgroup/memory.swap.max').read_text()), cgroup=Path('/proc/self/cgroup').read_text().strip())
    assert limits['memory_max'] == 16 * 1024 ** 3 and limits['memory_swap_max'] == 0, limits
    original = Path(sealed.__file__).resolve()
    assert ref.digest(original) == SEALED_SHA, 'Sealed scalar proof changed'
    protected = [args.weights.resolve(), args.rom.resolve(), args.core.resolve(), Path(__file__).resolve(), original, Path(ref.__file__).resolve()]
    before = {str(path): ref.digest(path) for path in protected}
    w = json.loads(args.weights.read_text())
    assert ref.validate_weights(w, True) == 16 and (w['weight_bits'], w['weight_fraction_bits']) in ((5, 4), (6, 5))
    out = args.output.resolve()
    if out.exists():
        raise FileExistsError('Preserve earlier proof attempts')
    out.mkdir(parents=True)
    rng = random.Random(0x3516)
    vectors = [[0]*16, [-64]*16, [63]*16, [63 if i%2 else -64 for i in range(16)], [-64 if i%2 else 63 for i in range(16)]]
    vectors += [[rng.randrange(-64, 64) for _ in range(16)] for _ in range(args.random_vectors)]
    prompts = ['hi', 'hello', 'bye', 'thanks', 'how are you', '', 'a', ' ', 'z', 'what is your name']
    prompts += [''.join(rng.choice(ref.ALPHABET) for _ in range(rng.randrange(1, 20))) for _ in range(args.random_prompts)]
    tb, generations, acc, interval, encoder_cycles, sums = make_tb(w, out, args.fused_bias, vectors, prompts)
    bound = sealed.bounds(w, acc)
    root = args.iverilog_root.resolve()
    library = next(path for path in (root/'lib/x86_64-linux-gnu/ivl', root/'lib/ivl') if path.is_dir())
    started = time.monotonic()
    command = [str(root/'bin/iverilog'), '-B', str(library), '-g2012', '-s', 'serial_fused_tb', '-o', str(out/'paired.vvp'), str(args.rom.resolve()), str(args.core.resolve()), str(tb)]
    compiled = subprocess.run(command, text=True, capture_output=True, timeout=args.timeout)
    (out/'compile.log').write_text(compiled.stdout+compiled.stderr)
    if compiled.returncode:
        raise RuntimeError(compiled.stderr)
    with (out/'rtl.log').open('w') as log_file:
        done = subprocess.run([str(root/'bin/vvp'), str(out/'paired.vvp')], text=True,
                              stdout=log_file, stderr=subprocess.STDOUT, timeout=args.timeout)
    log = (out/'rtl.log').read_text()
    assert done.returncode == 0 and 'PASS paired_serial' in log, log[-10000:]
    after = {str(path): ref.digest(path) for path in protected}
    assert before == after, 'Frozen paired proof source changed'
    counts = {key:int(value) for key,value in re.findall(r'(\w+)=(\d+)', log.split('PASS paired_serial')[-1])}
    encoder = [int(value) for value in re.findall(r'ENCODER_CYCLES (\d+)', log)]
    timing = []
    for line in log.splitlines():
        if line.startswith('OUTPUT_CYCLES '):
            sample, position, token, first, following, stall = map(int, line.split()[1:])
            timing.append(dict(sample=sample,position=position,token=token,generate_to_valid_cycles=first,previous_accept_to_valid_cycles=following,backpressure_cycles=stall))
    assert encoder and all(value == encoder_cycles for value in encoder)
    assert all(row['generate_to_valid_cycles'] == interval for row in timing if row['position'] == 0)
    assert all(row['previous_accept_to_valid_cycles'] == interval-1 for row in timing if row['position'] > 0)
    assert counts['rom_checks'] == 2048 and counts['product_checks'] == 2*((1 << w['weight_bits'])*128+45+512) and counts['paired_sum_checks'] == sums
    assert counts['decoder_cases'] == 1920 and counts['cap_generations'] == 6 and counts['aborts'] == 44
    (out/'verifier_source.py').write_bytes(Path(__file__).read_bytes())
    report = dict(passed=True, scope='Exact paired conditional prefixes/protocol; synthetic cap/tie overrides are testbench only.',
                  fused_output_bias=args.fused_bias, counts=counts, arithmetic_bounds=bound,
                  all_serial_intermediate_prefixes_proven=True, both_products_independently_checked=True,
                  weight_bits=w['weight_bits'], weight_fraction_bits=w['weight_fraction_bits'],
                  exhaustive_product_coefficients=list(range(-(1 << (w['weight_bits']-1)),1 << (w['weight_bits']-1))), exhaustive_product_hidden_values=list(range(-64,64)),
                  decoder_previous_token_coverage=list(range(30)), decoder_position_coverage=list(range(64)),
                  rom_pair_count=1024, original_rom_word_count=2048, sealed_scalar_proof_sha256=SEALED_SHA,
                  encoder_cycle_observations=encoder, timing=timing, first_output_valid_cycles=interval,
                  output_token_interval_cycles=interval, generation_samples=generations,
                  sources_sha256=after, testbench_sha256=ref.digest(tb), rtl_log_sha256=ref.digest(out/'rtl.log'),
                  seconds=round(time.monotonic()-started,3), **limits)
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True, counts=counts, encoder_cycles=encoder_cycles, first_output_valid_cycles=interval, output_token_interval_cycles=interval)))


if __name__ == '__main__':
    main()
