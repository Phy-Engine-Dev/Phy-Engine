#!/usr/bin/env python3
"""Read-only independent audit of final weights and proven hardware links.

No synthesis, inference, heldout evaluation or GPU use is performed. ROM words
are reconstructed by explicit destination addresses, independently of either
production exporter or binding helper.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

HOST_REPO = '/home/macromodel/Documents/phy-engine-plsav-20261013-fixed'
GATE_SHA = 'f28a033fed065633f9e830d84c20d5ac40b30b57a2864481f7bcaad7f6ab244a'
SEMANTICS = ('hidden','weight_bits','weight_fraction_bits','weight_scale','hidden_scale','decoder','position_bits','independent_context_projection')
TENSORS = ('wx','wh','bh','wo','bo','wp','wc')


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def words(w):
    data = [0] * 2048
    for token in range(30):
        for hidden in range(16):
            data[token*16+hidden] = w['wx'][token][hidden]
            if token not in (27,29):
                data[752+token*16+hidden] = w['wo'][hidden][token]
        if token not in (27,29):
            data[1232+token] = w['bo'][token]
    for dest in range(16):
        data[736+dest] = w['bh'][dest]
        for source in range(16):
            data[480+dest*16+source] = w['wh'][source][dest]
            data[1358+dest*16+source] = w['wc'][source][dest]
        for bit in range(6):
            data[1262+dest*6+bit] = w['wp'][bit][dest]
    return data


def flat(tensor):
    if isinstance(tensor,list):
        return [v for item in tensor for v in flat(item)]
    assert type(tensor) is int
    return [tensor]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=Path('/workspace'))
    parser.add_argument('--gate',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    def mapped(path):
        text = str(path)
        if text == HOST_REPO or text.startswith(HOST_REPO+'/'):
            result = repo / text[len(HOST_REPO):].lstrip('/')
        elif text == '/workspace' or text.startswith('/workspace/'):
            result = repo / text[len('/workspace'):].lstrip('/')
        else:
            result = Path(path)
        result = result.resolve()
        assert result.is_relative_to(repo), result
        return result
    limits = dict(memory_max=int(Path('/sys/fs/cgroup/memory.max').read_text()),
                  memory_swap_max=int(Path('/sys/fs/cgroup/memory.swap.max').read_text()))
    assert limits == {'memory_max':17179869184,'memory_swap_max':0}
    gate_path = args.gate.resolve()
    assert sha(gate_path) == GATE_SHA
    gate = json.loads(gate_path.read_text())
    assert gate['passed'] and gate['area_limit']==10000
    assert not gate['new_learned_integer_values_promoted'] and gate['heldout_evaluation_not_started_by_this_gate']
    protected = {gate_path:sha(gate_path),Path(__file__).resolve():sha(Path(__file__).resolve())}
    def checked(path,digest):
        path = mapped(path)
        assert sha(path)==digest,(path,digest)
        protected[path]=digest
        return path
    def read(path):
        return json.loads(path.read_text())
    variants=[]
    for candidate in gate['candidates']:
        final_path=checked(gate_path.parent/candidate['weights_path'],candidate['weights_sha256'])
        final=read(final_path)
        for variant in candidate['variants']:
            def linked(name):
                return checked(gate_path.parent/variant[name+'_path'],variant[name+'_sha256'])
            core,rom,binary,automatic,binding_path,proof_path,native_path = [linked(name) for name in (
                'core','rom','binary','sav','equivalence_report','independent_core_proof','native_actual_manual_sav_proof')]
            binding,proof,native=map(read,(binding_path,proof_path,native_path))
            assert binding['passed'] and proof['passed'] and native['passed']
            for name,digest in binding['sources_sha256'].items():
                checked(name,digest)
            for name,digest in proof['sources_sha256'].items():
                checked(name,digest)
            proven_candidates=[mapped(name) for name in proof['sources_sha256'] if name.endswith('/model/weights.json')]
            assert len(proven_candidates)==1
            proven=read(proven_candidates[0])
            assert all(final[name]==proven[name] and type(final[name]) is type(proven[name]) for name in SEMANTICS)
            assert final['hidden']==16 and final['hidden_scale']==64 and final['position_bits']==6
            assert final['decoder']=='conditional_previous_character_and_reply_position'
            assert final['independent_context_projection'] is True and final['wc'] != final['wh']
            assert (final['weight_bits'],final['weight_fraction_bits']) in ((5,4),(6,5))
            assert final['weight_scale']==1<<final['weight_fraction_bits']
            integer_counts={}
            for name in TENSORS:
                assert final[name]==proven[name],name
                actual=flat(final[name]); assert actual==flat(proven[name])
                assert all(-(1<<(final['weight_bits']-1))<=v<(1<<(final['weight_bits']-1)) for v in actual)
                integer_counts[name]=len(actual)
            assert sum(integer_counts.values())==1614
            assert integer_counts=={'wx':480,'wh':256,'bh':16,'wo':480,'bo':30,'wp':96,'wc':256}
            final_words,proven_words=words(final),words(proven)
            assert final_words==proven_words and len(final_words)==2048 and final_words[1614:]==[0]*434
            assert binding['tensor_integer_equality_checks']==integer_counts
            assert binding['inference_semantics']=={name:final[name] for name in SEMANTICS}
            assert binding['total_learned_integer_coefficients_checked']==1614 and binding['padded_rom_words_checked']==2048
            assert proof['counts']['rom_checks']==2048 and proof['counts']['decoder_cases']==1920
            assert proof['counts']['cap_generations']==6 and proof['counts']['aborts']==44
            assert proof['output_token_interval_cycles']==binding['output_token_cycles']==variant['output_token_cycles']
            assert sha(core) in proof['sources_sha256'].values() and sha(rom) in proof['sources_sha256'].values()
            exported_paths=[mapped(name) for name in binding['sources_sha256'] if name.endswith('/export-summary.json')]
            assert len(exported_paths)==1
            export_path=exported_paths[0];exported=read(export_path)
            assert exported['passed'] and exported['binary_sha256']==sha(binary)==gate['compiler_sha256']
            assert len(exported['exports'])==1
            area=exported['exports'][0]
            assert area['automatic_sha256']==sha(automatic)==binding['automatic_sav_sha256']
            manual=checked(export_path.parent/area['save'],area['sha256'])
            assert sha(manual)==binding['manual_sav_sha256']
            assert area['automatic']['elements']==binding['automatic_elements']==variant['whole_sav_components']<=10000
            assert area['elements']==binding['manual_elements']==variant['manual_sav_components']<=10000
            for key,expected in (('chat_lm.v',core),('model/weights.v',rom)):
                matches=[digest for name,digest in exported['hdl_sources_sha256'].items() if name.endswith('/'+key)]
                assert matches==[sha(expected)]
            for name,digest in exported['hdl_sources_sha256'].items():
                checked(export_path.parent.parent/name,digest)
            assert '-O4' in area['command'] and '--strict-export' in area['command'] and '--compact-io' in area['command']
            assert mapped(area['command'][0])==binary
            for sav,expected in ((automatic,area['automatic']), (manual,area)):
                status=json.loads(read(sav)['Experiment']['StatusSave'])
                assert len(status['Elements'])==expected['elements'] and len(status['Wires'])==expected['wires']
                assert dict(Counter(element['ModelID'] for element in status['Elements']))==expected['models']
                assert len({element['Identifier'] for element in status['Elements']})==len(status['Elements'])
            assert len(native['saved_hardware'])==1
            replay=native['saved_hardware'][0]
            assert replay['passed'] and replay['save_sha256']==sha(manual)
            assert replay['complete_sav_elements']==area['elements'] and replay['compared_phases']==binding['native_compared_phases']>0
            assert replay['physical_display_bit_checks']==2304 and replay['defined_control_bit_checks']>0
            rtl_path=core.parents[2]/'rtl/summary.json'
            rtl=read(rtl_path);protected[rtl_path]=sha(rtl_path)
            assert rtl['passed'] and rtl['oracle_sha256']==native['oracle_sha256']
            variants.append(dict(seed=candidate['seed'],name=variant['name'],final_model_sha256=sha(final_path),
                proven_model_sha256=sha(proven_candidates[0]),tensor_integer_counts=integer_counts,padded_words_compared=2048,
                automatic_sav_components=area['automatic']['elements'],manual_sav_components=area['elements'],
                output_token_cycles=proof['output_token_interval_cycles'],actual_sav_component_arrays_checked=True,
                native_manual_phases=replay['compared_phases'],core_proof_sha256=sha(proof_path),native_proof_sha256=sha(native_path)))
    assert all(sha(path)==digest for path,digest in protected.items())
    output=args.output.resolve()
    assert not output.exists()
    output.parent.mkdir(parents=True,exist_ok=True)
    report=dict(passed=True,scope='Independent final tensor/semantic/ROM correspondence and exact artifact hashes; no heldout evaluation or new RTL/native run.',
                gate_sha256=sha(gate_path),variants=variants,protected_artifact_count=len(protected),
                sources_sha256={str(path):digest for path,digest in protected.items()},**limits)
    output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=True,variants=variants,output=str(output),report_sha256=sha(output))))


if __name__=='__main__':main()
