#!/usr/bin/env python3
"""Derive six-bit Q5 serial verification from the sealed Q4 proof.

All phase observers and protocol fixtures remain unchanged. In-memory edits
permit Q5 and expand the exhaustive product/carry coefficient range to 64.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

SEALED_SERIAL_SHA256='20a7320cba9551a80f08503950e7b051f62d5c747adfdf84a7e4f5e41fb95bb4'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--output',type=Path,required=True)
    args,_=parser.parse_known_args()
    reference=Path(__file__).resolve().with_name('verify_serial_fused.py')
    assert sha(reference)==SEALED_SERIAL_SHA256,'The sealed Q4 source changed'
    source=reference.read_text()
    changes=[
        ('h=ref.validate_weights(w)','h=ref.validate_weights(w,True)'),
        ("assert h==16 and w['weight_bits']==5 and w['weight_fraction_bits']==4",
         "assert h==16 and w['weight_bits']==6 and w['weight_fraction_bits']==5"),
        ('for c in (-16,0,15)','for c in (-(1<<(wb-1)),0,(1<<(wb-1))-1)'),
        ('rng.randrange(-16,16)','rng.randrange(-(1<<(wb-1)),1<<(wb-1))'),
        ('exhaustive_product_coefficients=list(range(-16,16))',
         "exhaustive_product_coefficients=list(range(-(1<<(w['weight_bits']-1)),1<<(w['weight_bits']-1)))"),
        ("scope='Accepted frozen weights; exact ROM, signed integer prefixes and protocol proof. Cap/tie overrides exist only inside TB.'",
         "scope='Six-bit Q5 conditional weights; exact ROM, signed integer prefixes and protocol proof. Cap/tie overrides exist only inside TB.'"),
    ]
    for old,new in changes:
        assert source.count(old)==1,old
        source=source.replace(old,new,1)
    namespace={'__name__':'__main__','__file__':str(Path(__file__).resolve())}
    exec(compile(source,str(reference),'exec'),namespace)
    assert sha(reference)==SEALED_SERIAL_SHA256,'The original Q4 verifier changed while proving Q5'
    path=args.output.resolve()/'summary.json'
    report=json.loads(path.read_text())
    assert report['passed'] and report['arithmetic_bounds']['accumulator_bits']==17
    assert report['exhaustive_product_coefficients']==list(range(-32,32))
    assert report['counts']['product_checks']==8192+45+512
    report['unmodified_q4_reference']={
        'path':str(reference),'sha256':SEALED_SERIAL_SHA256,
        'in_memory_executed_source_sha256':hashlib.sha256(source.encode()).hexdigest(),
        'exact_transformations':[{'old':old,'new':new} for old,new in changes],
        'unchanged':'Integer tensor orientation, 2048 ROM addresses, 1920 conditional context/position cases, true phase observers, ties, cap, backpressure and reset checks'}
    path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'q5_wrapper_passed':True,'sealed_q4_source_unchanged':True,'exhaustive_coefficients':64,
                      'accumulator_bits':17,'output':str(path)}))


if __name__=='__main__':main()
