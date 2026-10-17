#!/usr/bin/env python3
"""Independently prove pair coefficients and all four-state pair addresses."""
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
    parser.add_argument('--paired', type=Path, required=True)
    parser.add_argument('--iverilog-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = [args.weights.resolve(), args.original.resolve(), args.paired.resolve(), Path(__file__).resolve()]
    before = {str(p): sha(p) for p in inputs}
    w = json.loads(args.weights.read_text())
    h, bits = w['hidden'], w['weight_bits']
    assert h == 16
    # Derive the layout independently, without importing the ROM exporter.
    data = []
    for token in range(30):
        for dest in range(h): data.append(w['wx'][token][dest])
    for dest in range(h):
        for src in range(h): data.append(w['wh'][src][dest])
    for dest in range(h): data.append(w['bh'][dest])
    for token in range(30):
        for src in range(h): data.append(w['wo'][src][token] if token not in (27, 29) else 0)
    for token in range(30): data.append(w['bo'][token] if token not in (27, 29) else 0)
    for dest in range(h):
        for bit in range(6): data.append(w['wp'][bit][dest])
    for dest in range(h):
        for src in range(h): data.append(w['wc'][src][dest])
    assert len(data) <= 2048
    padded = data + [0] * (2048-len(data))
    setup = '\n'.join(f'expected[{a}]={v};' for a,v in enumerate(padded) if v)
    tb = f'''`timescale 1ns/1ps
module paired_rom_tb;
reg [9:0] pair_address;wire signed [{bits-1}:0] even_value,odd_value,original_even,original_odd;
integer expected[0:2047];integer i,n,b,digit,unknown_count;
integer known_checks=0,unknown_checks=0;
chat_lm_weights_pair p(.pair_address(pair_address),.weight_even(even_value),.weight_odd(odd_value));
chat_lm_weights a(.address({{pair_address,1'b0}}),.value(original_even));
chat_lm_weights b0(.address({{pair_address,1'b1}}),.value(original_odd));
initial begin
for(i=0;i<2048;i=i+1)expected[i]=0;
{setup}
for(n=0;n<1048576;n=n+1)begin
 unknown_count=0;
 for(b=0;b<10;b=b+1)begin
  digit=(n>>(2*b))&3;
  case(digit)
   0:pair_address[b]=1'b0;1:pair_address[b]=1'b1;
   2:begin pair_address[b]=1'bx;unknown_count=unknown_count+1;end
   3:begin pair_address[b]=1'bz;unknown_count=unknown_count+1;end
  endcase
 end
 #1;
 if(unknown_count)begin
  if(even_value !== {bits}'sd0 || odd_value !== {bits}'sd0 || original_even !== {bits}'sd0 || original_odd !== {bits}'sd0)
   $fatal(1,"unknown pair address mismatch %b",pair_address);
  unknown_checks=unknown_checks+1;
 end else begin
  if($signed(even_value)!==expected[2*pair_address] || $signed(odd_value)!==expected[2*pair_address+1]
     || even_value !== original_even || odd_value !== original_odd)
   $fatal(1,"paired coefficient mismatch pair=%0d even=%0d odd=%0d",pair_address,$signed(even_value),$signed(odd_value));
  known_checks=known_checks+1;
 end
end
$display("PASS exact_paired_rom known_pairs=%0d unknown_pairs=%0d",known_checks,unknown_checks);$finish;
end
endmodule
'''
    (out/'tb.v').write_text(tb)
    root = args.iverilog_root.resolve()
    lib = next(p for p in (root/'lib/x86_64-linux-gnu/ivl',root/'lib/ivl') if p.is_dir())
    started = time.monotonic()
    compiled = subprocess.run([str(root/'bin/iverilog'), '-B',str(lib),'-g2012','-s','paired_rom_tb',
                               '-o',str(out/'proof.vvp'),str(args.original),str(args.paired),str(out/'tb.v')],
                              text=True,capture_output=True,timeout=120)
    (out/'compile.log').write_text(compiled.stdout+compiled.stderr)
    assert compiled.returncode == 0, compiled.stderr
    ran = subprocess.run([str(root/'bin/vvp'),str(out/'proof.vvp')],text=True,capture_output=True,timeout=600)
    (out/'rtl.log').write_text(ran.stdout+ran.stderr)
    assert ran.returncode == 0 and 'PASS exact_paired_rom known_pairs=1024 unknown_pairs=1047552' in ran.stdout, ran.stdout+ran.stderr
    after = {str(p):sha(p) for p in inputs}
    assert before == after
    report = dict(passed=True,all_known_pairs_checked=1024,all_known_words_checked=2048,
                  all_four_state_unknown_pairs_checked=1047552,unreachable_control_words_zero=34,
                  padding_words_zero=2048-len(data),sources_sha256=after,
                  rtl_log_sha256=sha(out/'rtl.log'),seconds=round(time.monotonic()-started,3))
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
