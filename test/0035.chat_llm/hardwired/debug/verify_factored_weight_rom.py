#!/usr/bin/env python3
"""Compare original/factored ROMs with independent signed words and X/Z defaults."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--factored', type=Path, required=True)
    parser.add_argument('--iverilog-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        raise FileExistsError('Preserve previous proof receipts')
    out.mkdir(parents=True)
    original, factored, weights = (path.resolve() for path in (args.original, args.factored, args.weights))
    before = {str(path): sha(path) for path in (original, factored, weights, Path(__file__).resolve())}
    w = json.loads(weights.read_text())
    h, bits = w['hidden'], w['weight_bits']
    values = []
    for name in ('wx', 'wh'):
        if name == 'wx':
            values += [w[name][token][dest] for token in range(30) for dest in range(h)]
        else:
            values += [w[name][source][dest] for dest in range(h) for source in range(h)]
    values += w['bh']
    values += [w['wo'][source][token] if token not in (27, 29) else 0
               for token in range(30) for source in range(h)]
    values += [value if token not in (27, 29) else 0 for token, value in enumerate(w['bo'])]
    values += [w['wp'][bit][dest] for dest in range(h) for bit in range(6)]
    values += [w['wc'][source][dest] for dest in range(h) for source in range(h)]
    ab = (len(values) - 1).bit_length()
    padded = values + [0] * ((1 << ab) - len(values))
    source = original.read_text()
    marker = 'module chat_lm_weights('
    assert source.count(marker) == 1
    (out / 'original_renamed.v').write_text(source.replace(marker, 'module original_chat_lm_weights(', 1))
    assignments = '\n'.join(f'        expected[{index}]={value};' for index, value in enumerate(padded) if value)
    tb = f'''`timescale 1ns/1ps
module rom_factor_tb;
    reg [{ab-1}:0] address;wire signed [{bits-1}:0] original_value,factored_value;
    integer expected[0:{(1<<ab)-1}];integer i,n,digit,work,bit_index,unknown_count,known_checks=0,unknown_checks=0;
    original_chat_lm_weights a(.address(address),.value(original_value));
    chat_lm_weights b(.address(address),.value(factored_value));
    task check_unknown;begin #1;
        if(original_value !== {bits}'sd0 || factored_value !== {bits}'sd0)
            $fatal(1,"unknown-address default mismatch addr=%b original=%b factored=%b",address,original_value,factored_value);
        unknown_checks=unknown_checks+1;
    end endtask
    initial begin
        for(i=0;i<{1<<ab};i=i+1) expected[i]=0;
{assignments}
        for(i=0;i<{1<<ab};i=i+1)begin address=i;#1;
            if($signed(original_value)!==expected[i] || $signed(factored_value)!==expected[i])
                $fatal(1,"known word mismatch addr=%0d expected=%0d original=%0d factored=%0d",i,expected[i],$signed(original_value),$signed(factored_value));
            known_checks=known_checks+1;
        end
        // Every ternary 0/1/X address, plus Z at every bit and mixed X/Z.
        for(n=0;n<{3**ab};n=n+1)begin work=n;unknown_count=0;
            for(bit_index=0;bit_index<{ab};bit_index=bit_index+1)begin
                digit=work%3;work=work/3;
                if(digit==2)begin address[bit_index]=1'bx;unknown_count=unknown_count+1;end
                else address[bit_index]=digit!=0;
            end
            if(unknown_count)check_unknown;
        end
        for(i=0;i<{1<<ab};i=i+1)begin
            for(bit_index=0;bit_index<{ab};bit_index=bit_index+1)begin address=i;address[bit_index]=1'bz;check_unknown;end
        end
        address={{ {ab}{{1'bx}} }};check_unknown;address={{ {ab}{{1'bz}} }};check_unknown;
        $display("PASS exact_factored_rom known_checks=%0d unknown_checks=%0d",known_checks,unknown_checks);$finish;
    end
endmodule
'''
    (out / 'tb.v').write_text(tb)
    root = args.iverilog_root.resolve()
    library = next(path for path in (root / 'lib/x86_64-linux-gnu/ivl', root / 'lib/ivl') if path.is_dir())
    started = time.monotonic()
    command = [str(root / 'bin/iverilog'), '-B', str(library), '-g2012', '-s', 'rom_factor_tb',
               '-o', str(out / 'rom.vvp'), str(out / 'original_renamed.v'), str(factored), str(out / 'tb.v')]
    compiled = subprocess.run(command, text=True, capture_output=True, timeout=120)
    (out / 'compile.log').write_text(compiled.stdout + compiled.stderr)
    if compiled.returncode:
        raise RuntimeError(compiled.stderr)
    ran = subprocess.run([str(root / 'bin/vvp'), str(out / 'rom.vvp')], text=True, capture_output=True, timeout=600)
    (out / 'rtl.log').write_text(ran.stdout + ran.stderr)
    assert ran.returncode == 0 and 'PASS exact_factored_rom' in ran.stdout, ran.stdout + ran.stderr
    after = {path: sha(Path(path)) for path in before}
    assert before == after
    report = {'passed': True, 'all_known_addresses_checked': 1 << ab,
              'all_ternary_unknown_addresses_checked': 3 ** ab - (1 << ab),
              'z_checks': (1 << ab) * ab + 2, 'unreachable_control_words_zero': 34,
              'padding_words_zero': (1 << ab) - len(values), 'sources_sha256': after,
              'rtl_log_sha256': sha(out / 'rtl.log'), 'seconds': round(time.monotonic() - started, 3)}
    (out / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
