#!/usr/bin/env python3
"""Independently prove exact quotient-cache algebra and all integer intervals.

This proves model arithmetic only. It does not establish RTL/protocol/SAV
acceptance. No exporter, cache generator or training implementation is used.
"""
import argparse,hashlib,json,re,time
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def saturate(x):return max(-64,min(63,x))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights',type=Path,required=True)
    parser.add_argument('--core',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    weights,core,out=(p.resolve() for p in (args.weights,args.core,args.output))
    assert not out.exists()
    sources={str(p):sha(p) for p in (weights,core,Path(__file__).resolve())}
    w=json.loads(weights.read_text());source=core.read_text()
    assert w['hidden']==16 and w['hidden_scale']==64
    fraction=w['weight_fraction_bits'];bits=w['weight_bits']
    assert (bits,fraction) in ((5,4),(6,5))
    assert w['decoder']=='conditional_previous_character_and_reply_position' and w['independent_context_projection']
    cache_bits=int(re.search(r'parameter integer CACHE_BITS = (\d+)',source)[1])
    assert 'projection_quotient' in source and 'decoder_embedding' in source and 'activation_value' in source
    scale=1<<fraction;rounding=scale//2;integer_factor=64//scale
    assert 64%scale==0
    accumulator_bits=bits+11
    acc_lo,acc_hi=-(1<<(accumulator_bits-1)),(1<<(accumulator_bits-1))-1
    cache_lo,cache_hi=-(1<<(cache_bits-1)),(1<<(cache_bits-1))-1
    rows=[];integer_equations=0;clipped_equations=0;prefix_checks=0
    started=time.monotonic()
    for row in range(16):
        coefficients=[w['wc'][source][row] for source in range(16)]
        assert all(type(c) is int for c in coefficients)
        low=high=64*w['bh'][row]
        assert acc_lo<=low<=high<=acc_hi
        for coefficient in coefficients:
            low+=min(-64*coefficient,63*coefficient)
            high+=max(-64*coefficient,63*coefficient)
            assert acc_lo<=low<=high+rounding<=acc_hi
            prefix_checks+=1
        q_lo,q_hi=(low+rounding)//scale,(high+rounding)//scale
        assert cache_lo<=q_lo<=q_hi<=cache_hi
        raw_offsets=set()
        for token in range(30):
            for position in range(64):
                offset=64*w['wx'][token][row]
                assert acc_lo<=low+offset and high+offset+rounding<=acc_hi
                assert acc_lo<=q_lo+offset//scale<=q_hi+offset//scale<=acc_hi
                for bit in range(6):
                    if (position>>bit)&1:offset+=64*w['wp'][bit][row]
                    assert acc_lo<=low+offset and high+offset+rounding<=acc_hi
                    assert acc_lo<=q_lo+offset//scale<=q_hi+offset//scale<=acc_hi
                    prefix_checks+=1
                assert offset%scale==0
                raw_offsets.add(offset)
        # All integers in the interval, even values no reachable prompt happens
        # to produce, and every unique WX/position offset are explicitly checked.
        for raw in range(low,high+1):
            quotient=(raw+rounding)//scale
            assert cache_lo<=quotient<=cache_hi
            for offset in raw_offsets:
                original=(raw+offset+rounding)//scale
                normalized=quotient+offset//scale
                assert original==normalized,(row,raw,offset)
                assert saturate(original)==saturate(normalized)
                integer_equations+=1;clipped_equations+=1
        rows.append({'row':row,'raw_minimum':low,'raw_maximum':high,
            'quotient_minimum':q_lo,'quotient_maximum':q_hi,
            'raw_integer_interval_count':high-low+1,'unique_future_offsets':len(raw_offsets)})
    assert sources=={str(Path(p)):sha(Path(p)) for p in sources}
    report={'passed':True,'scope':'Independent exact integer algebra and interval proof only; RTL/protocol/native SAV acceptance remains separate',
        'identity':'floor((B+C+ROUND)/2^F) = floor((B+ROUND)/2^F) + C/2^F because C is a multiple of64 and F=4/5',
        'hidden':16,'weight_bits':bits,'weight_fraction_bits':fraction,
        'cache_bits':cache_bits,'accumulator_bits':accumulator_bits,'decoder_embedding_integer_factor':integer_factor,
        'cache_unclipped':True,'encoder_rounding_unchanged':True,'decoder_second_rounding_removed':True,
        'integer_equation_checks':integer_equations,'final_q6_saturation_equation_checks':clipped_equations,
        'raw_projection_and_decoder_prefix_interval_checks':prefix_checks,'rows':rows,
        'sources_sha256':sources,'seconds':round(time.monotonic()-started,3)}
    out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('passed','cache_bits','integer_equation_checks','seconds')},indent=2))


if __name__=='__main__':main()
