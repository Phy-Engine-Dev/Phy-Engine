#!/usr/bin/env python3
"""Prove partial quotient caching restored to the unchanged raw decoder scale."""
import hashlib
from pathlib import Path


REFERENCE_SHA = '4058fd11d7083bbd56c079007de2fdc63a33b847609db963a85374cea5c0dea3'


def once(source, before, after):
    assert source.count(before) == 1, before
    return source.replace(before, after)


def main():
    original = Path(__file__).with_name('prove_context_quotient.py').resolve()
    raw = original.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == REFERENCE_SHA, 'Sealed full-cache algebra proof changed'
    source = raw.decode()
    source = once(source, '(weights,core,Path(__file__).resolve())',
                  '(weights,core,Path(__file__).resolve(),Path(ORIGINAL_REFERENCE_PATH))')
    marker = "    cache_bits=int(re.search(r'parameter integer CACHE_BITS = (\\d+)',source)[1])"
    source = once(source, marker, marker + '''
    cache_rows=int(re.search(r'parameter integer CACHE_ROWS = (\\d+)',source)[1])
    assert cache_rows in (4,8,16)
    assert cache_bits+fraction<=bits+11
    for name,expected in (('WEIGHT_BITS',bits),('WEIGHT_FRACTION',fraction)):
        assert int(re.search(r'parameter integer '+name+r' = (\\d+)',source)[1])==expected''')
    source = once(source,
        "    assert 'projection_quotient' in source and 'decoder_embedding' in source and 'activation_value' in source",
        "    assert 'projection_quotient' in source and 'cached_projection' in source and 'activation_value' not in source")
    source = once(source, 'for row in range(16):', 'for row in range(cache_rows):')
    old_prefix = '                assert acc_lo<=q_lo+offset//scale<=q_hi+offset//scale<=acc_hi'
    assert source.count(old_prefix) == 2
    source = source.replace(old_prefix,
        '                assert acc_lo<=q_lo*scale+offset and q_hi*scale+offset+rounding<=acc_hi')
    source = once(source, '                normalized=quotient+offset//scale',
                  '                normalized=(quotient*scale+offset+rounding)//scale')
    source = once(source,
        "        'identity':'floor((B+C+ROUND)/2^F) = floor((B+ROUND)/2^F) + C/2^F because C is a multiple of64 and F=4/5',",
        "        'identity':'floor((floor((B+ROUND)/2^F)*2^F+C+ROUND)/2^F) = floor((B+C+ROUND)/2^F) because C is divisible by2^F and 0<=ROUND<2^F',")
    source = once(source, "        'hidden':16,'weight_bits':bits", "        'hidden':16,'cache_rows':cache_rows,'weight_bits':bits")
    source = once(source,
        "        'cache_unclipped':True,'encoder_rounding_unchanged':True,'decoder_second_rounding_removed':True,",
        "        'cache_unclipped':True,'encoder_rounding_unchanged':True,'raw_decoder_act_rounding_unchanged':True,\n"
        "        'uncached_rows_retain_original_model_arithmetic':True,\n"
        "        'unmodified_algebra_reference':{'path':ORIGINAL_REFERENCE_PATH,'sha256':ORIGINAL_REFERENCE_SHA,'executed_source_sha256':EXECUTED_REFERENCE_SHA},")
    namespace = {'__name__': '__main__', '__file__': str(Path(__file__).resolve()),
                 'ORIGINAL_REFERENCE_PATH': str(original), 'ORIGINAL_REFERENCE_SHA': REFERENCE_SHA,
                 'EXECUTED_REFERENCE_SHA': hashlib.sha256(source.encode()).hexdigest()}
    exec(compile(source, str(original) + '[partial-raw-scale-derivative]', 'exec'), namespace)
    assert hashlib.sha256(original.read_bytes()).hexdigest() == REFERENCE_SHA


if __name__ == '__main__':
    main()
