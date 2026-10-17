#!/usr/bin/env python3
"""Bind a metadata-only model file to an already proven exact circuit.

All seven integer tensors, semantic format fields and every padded ROM word
must match. This reuses acceptance only for identical circuitry and model
math; it makes no claim about a different quantization or learned values.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from model_contract import validate_model


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def flat_tensor(value):
    if isinstance(value,list):
        return [number for item in value for number in flat_tensor(item)]
    assert type(value) is int
    return [value]


def independent_words(w):
    h=w['hidden']
    values=[]
    for token in range(30):
        for neuron in range(h):values.append(w['wx'][token][neuron])
    for neuron in range(h):
        for source in range(h):values.append(w['wh'][source][neuron])
    values.extend(w['bh'])
    for token in range(30):
        for source in range(h):values.append(0 if token in (27,29) else w['wo'][source][token])
    values.extend(0 if token in (27,29) else w['bo'][token] for token in range(30))
    for neuron in range(h):
        for position_bit in range(6):values.append(w['wp'][position_bit][neuron])
    for neuron in range(h):
        for source in range(h):values.append(w['wc'][source][neuron])
    assert len(values)==1614
    return values+[0]*434


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('new-weights','proven-weights','core','rom','export-summary','core-proof','native-proof','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():raise FileExistsError('Preserve existing binding receipts')
    paths={name:getattr(args,name).resolve() for name in ('new_weights','proven_weights','core','rom','export_summary','core_proof','native_proof')}
    paths['binding_source']=Path(__file__).resolve()
    before={name:sha(path) for name,path in paths.items()}
    old=json.loads(paths['proven_weights'].read_text())
    new=json.loads(paths['new_weights'].read_text())
    assert validate_model(new)==validate_model(old),'Different integer model contract'
    fields=('hidden','weight_bits','weight_fraction_bits','weight_scale','hidden_scale','decoder','position_bits','independent_context_projection')
    semantics={name:old[name] for name in fields}
    assert semantics=={name:new[name] for name in fields},'Different inference semantics'
    assert semantics['hidden']==16 and semantics['hidden_scale']==64 and semantics['position_bits']==6
    assert semantics['decoder']=='conditional_previous_character_and_reply_position'
    assert semantics['independent_context_projection'] is True
    checks={}
    for name in ('wx','wh','bh','wo','bo','wp','wc'):
        assert new[name]==old[name],f'Different learned tensor: {name}'
        a,b=flat_tensor(old[name]),flat_tensor(new[name])
        assert a==b
        checks[name]=len(a)
    assert sum(checks.values())==1614
    original_words,new_words=independent_words(old),independent_words(new)
    assert original_words==new_words and len(new_words)==2048
    core_proof=json.loads(paths['core_proof'].read_text())
    native=json.loads(paths['native_proof'].read_text())
    exported=json.loads(paths['export_summary'].read_text())
    assert core_proof['passed'] and native['passed']
    proven_hashes=set(core_proof['sources_sha256'].values())
    assert all(before[name] in proven_hashes for name in ('proven_weights','core','rom'))
    hdl=exported['hdl_sources_sha256']
    assert any(name.endswith('/chat_lm.v') and value==before['core'] for name,value in hdl.items())
    assert any(name.endswith('/model/weights.v') and value==before['rom'] for name,value in hdl.items())
    assert len(exported['exports'])==1
    area=exported['exports'][0]
    assert area['automatic']['elements']<=10000
    assert len(native['saved_hardware'])==1
    replay=native['saved_hardware'][0]
    assert replay['passed'] and replay['save_sha256']==area['sha256']
    assert all(sha(path)==before[name] for name,path in paths.items())
    report={'passed':True,'scope':'Identical integer model math and circuitry; JSON metadata may differ. Existing complete SAV area and independent/native proofs remain bound.',
        'tensor_integer_equality_checks':checks,'total_learned_integer_coefficients_checked':1614,
        'padded_rom_words_checked':2048,'unused_output_control_words':34,'zero_padding_words':434,
        'inference_semantics':semantics,'weights_file_metadata_only_change':before['new_weights']!=before['proven_weights'],
        'automatic_elements':area['automatic']['elements'],'manual_elements':area['elements'],
        'automatic_sav_sha256':area['automatic_sha256'],'manual_sav_sha256':area['sha256'],
        'output_token_cycles':core_proof['output_token_interval_cycles'],
        'native_compared_phases':replay['compared_phases'],
        'new_training_quality_claim':False,
        'sources_sha256':{str(paths[name]):value for name,value in before.items()}}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
