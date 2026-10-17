#!/usr/bin/env python3
"""Export dense integer inference RTL and one exact paired coefficient ROM."""
import argparse
import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(weights):
    h,b,f=weights['hidden'],weights['weight_bits'],weights['weight_fraction_bits']
    assert h in (4,8) and b in (2,3) and 1<=f<=2
    assert weights.get('weight_scale',1<<f)==1<<f
    assert weights.get('hidden_scale',64)==64 and weights.get('hidden_fraction_bits',6)==6
    assert weights.get('position_bits',6)==6
    assert weights.get('independent_context_projection') is True
    assert weights.get('fixed_residual_diagonal',0)==0
    shape={'wx':(30,h),'wh':(h,h),'bh':(h,),'wo':(h,30),'bo':(30,),
           'wp':(6,h),'wc':(h,h)}
    def tensor(value,dims):
        if not dims:
            assert type(value) is int and -(1<<(b-1))<=value<(1<<(b-1))
            return
        assert type(value) is list and len(value)==dims[0]
        for child in value:tensor(child,dims[1:])
    for name,dims in shape.items():tensor(weights[name],dims)
    return h,b,f


def ordered_words(w):
    h=w['hidden']
    return ([v for row in w['wx'] for v in row]+
            [w['wh'][s][d] for d in range(h) for s in range(h)]+w['bh']+
            [w['wo'][s][t] if t not in (27,29) else 0 for t in range(30) for s in range(h)]+
            [v if t not in (27,29) else 0 for t,v in enumerate(w['bo'])]+
            [w['wp'][bit][d] for d in range(h) for bit in range(6)]+
            [w['wc'][s][d] for d in range(h) for s in range(h)])


def paired_rom(w,low_bits):
    words=ordered_words(w);bits=w['weight_bits'];ab=(len(words)-1).bit_length()
    padded=words+[0]*((1<<ab)-len(words));mask=(1<<bits)-1
    pairs=[(padded[i]&mask)|((padded[i+1]&mask)<<bits) for i in range(0,len(padded),2)]
    pair_ab=ab-1;lb=1<<low_bits;upper_bits=pair_ab-low_bits
    assert 1<=low_bits<pair_ab
    patterns={};planes=[]
    for bit in range(bits*2):
        groups={}
        for block in range(1<<upper_bits):
            pattern=sum(((pairs[block*lb+i]>>bit)&1)<<i for i in range(lb))
            if not pattern:continue
            canonical=min(pattern,pattern^((1<<lb)-1));inverse=canonical!=pattern
            if canonical and canonical not in patterns:patterns[canonical]=len(patterns)
            expr=f'pattern_{patterns[canonical]}' if canonical else "1'b0"
            if inverse:expr='(low_valid && ~'+expr+')'
            groups.setdefault(expr,[]).append(block)
        planes.append(groups)
    lines=[f'module tiny_weights_pair(input wire [{pair_ab-1}:0] pair_address,',
           f'output wire signed [{bits-1}:0] weight_even,weight_odd);',
           f'reg [{bits*2-1}:0] packed_weights;',
           f'assign weight_even=packed_weights[{bits-1}:0];',
           f'assign weight_odd=packed_weights[{bits*2-1}:{bits}];',
           'reg low_valid;',f'always @* begin low_valid=0;case(pair_address[{low_bits-1}:0])',
           ','.join(f"{low_bits}'d{i}" for i in range(lb))+':low_valid=1;',
           'default:begin end endcase end']
    for pattern,index in patterns.items():
        lines+=[f'reg pattern_{index};',f'always @* begin pattern_{index}=0;case(pair_address[{low_bits-1}:0])',
                ','.join(f"{low_bits}'d{i}" for i in range(lb) if (pattern>>i)&1)+f':pattern_{index}=1;',
                'default:begin end endcase end']
    for bit,groups in enumerate(planes):
        lines.append(f'always @* begin packed_weights[{bit}]=0;case(pair_address[{pair_ab-1}:{low_bits}])')
        for expr,blocks in groups.items():
            lines.append(','.join(f"{upper_bits}'d{i}" for i in blocks)+f':packed_weights[{bit}]={expr};')
        lines.append('default:begin end endcase end')
    lines+=['endmodule','']
    return '\n'.join(lines),{'logical_words':len(words),'padded_words':len(padded),
        'paired_words':len(pairs),'address_bits':ab,'pair_address_bits':pair_ab,
        'low_pair_address_bits':low_bits,'shared_low_patterns':len(patterns),
        'unreachable_output_control_words_zero':2*w['hidden']+2,
        'padding_words_zero':len(padded)-len(words),'unknown_address_default_zero':True}


def guard_accumulator(w,bits):
    """Conservative Q6 Cartesian intervals for every actual serial prefix."""
    h=w['hidden'];rounding=1<<(w['weight_fraction_bits']-1)
    bounds={name:[0,0] for name in ('encoder','decoder','scores')};checks=0
    def check(low,high,kind,rounded=False):
        nonlocal checks
        assert -(1<<(bits-1))<=low<=high<(1<<(bits-1)),(kind,low,high,bits)
        if rounded:assert high+rounding<(1<<(bits-1)) and low+rounding>=-(1<<(bits-1))
        bounds[kind][0]=min(bounds[kind][0],low);bounds[kind][1]=max(bounds[kind][1],high)
        checks+=1
    for token in range(30):
        for dest in range(h):
            low=high=64*w['wx'][token][dest];check(low,high,'encoder')
            low+=64*w['bh'][dest];high+=64*w['bh'][dest];check(low,high,'encoder')
            for src in range(h):
                c=w['wh'][src][dest];low+=min(-64*c,63*c);high+=max(-64*c,63*c)
                check(low,high,'encoder')
            check(low,high,'encoder',True)
            for position in range(64):
                low=high=64*w['wx'][token][dest];check(low,high,'decoder')
                low+=64*w['bh'][dest];high+=64*w['bh'][dest];check(low,high,'decoder')
                for bit in range(6):
                    if (position>>bit)&1:low+=64*w['wp'][bit][dest];high+=64*w['wp'][bit][dest]
                    check(low,high,'decoder')
                for src in range(h):
                    c=w['wc'][src][dest];low+=min(-64*c,63*c);high+=max(-64*c,63*c)
                    check(low,high,'decoder')
                check(low,high,'decoder',True)
    for token in list(range(27))+[28]:
        low=high=64*w['bo'][token];check(low,high,'scores')
        for src in range(h):
            c=w['wo'][src][token];low+=min(-64*c,63*c);high+=max(-64*c,63*c)
            check(low,high,'scores')
    return {'passed':True,'conservative_prefix_interval_checks':checks,
            'raw_prefix_bounds':bounds,'rounded_addition_checked':True,'accumulator_bits':bits}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--low-bits',type=int,default=2)
    args=parser.parse_args()
    source=args.weights.resolve();out=args.output.resolve()
    assert not out.exists(),'Preserve all previous generated cores and metadata'
    before=sha(source);w=json.loads(source.read_text());h,b,f=validate(w)
    template=Path(__file__).resolve().with_name('tiny_core.v.in')
    rom,meta=paired_rom(w,args.low_bits)
    acc_bits=b+(h+8-1).bit_length()+6
    accumulator_guard=guard_accumulator(w,acc_bits)
    def literal(value):return ('-' if value<0 else '')+f"{b}'sd{abs(value)}"
    biases='\n'.join(f"            5'd{t}:output_bias_weight={literal(w['bo'][t])};" for t in list(range(27))+[28])
    text=template.read_text()
    for key,value in {'HIDDEN':h,'WEIGHT_BITS':b,'FRACTION':f,'ACC_BITS':acc_bits,
                      'ADDRESS_BITS':meta['address_bits'],'OUTPUT_BIAS_CASE':biases}.items():
        marker='@'+key+'@';assert marker in text;text=text.replace(marker,str(value))
    assert '@' not in text.replace('always @','')
    (out/'model').mkdir(parents=True)
    (out/'tiny_core.v').write_text(text)
    (out/'model/weights.v').write_text(rom)
    metadata={**meta,'kind':'Dense conditional integer neural inference; paired MAC and fused coefficient bias/argmax',
        'hidden':h,'weight_bits':b,'weight_fraction_bits':f,'hidden_scale':64,'accumulator_bits':acc_bits,
        'input_token_cycles_static':h*(h//2+3)+2,
        'output_token_cycles_static':h*(h//2+9)+28*(h//2)+2,
        'accumulator_guard':accumulator_guard,
        'static_cycles_pending_actual_RTL_measurement':True,'neural_inference_uses_all_seven_tensors':True,
        'no_reply_lookup_or_host_inference':True,'weights_source':str(source),'weights_sha256':before,
        'core_sha256':sha(out/'tiny_core.v'),'rom_sha256':sha(out/'model/weights.v'),
        'generator_sha256':sha(Path(__file__).resolve()),'template_sha256':sha(template)}
    (out/'core-metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    assert sha(source)==before,'Training JSON drift'
    print(json.dumps(metadata,indent=2))


if __name__=='__main__':main()
