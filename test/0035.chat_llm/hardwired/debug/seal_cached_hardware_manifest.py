#!/usr/bin/env python3
"""Seal actual cache SAV area and explicit transitive ROM/clock proof bindings."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def bound(report, suffix, digest):
    matches=[v for k,v in report['sources_sha256'].items() if k.endswith(suffix)]
    assert matches==[digest], (suffix,matches,digest)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--variant',required=True)
    parser.add_argument('--independent-root',type=Path,required=True)
    parser.add_argument('--reference-rom-proof',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    repo,root,independent,out=[p.resolve() for p in (args.repo,args.root,args.independent_root,args.output)]
    assert not out.exists(), 'Preserve every prior hardware seal'
    name=args.variant
    base=root/(name+'-model')/'test/0035.chat_llm'
    areas=root/(name+'-whole-sav')
    artifacts={'physical_weights':base/'model/weights.json','core':base/'chat_lm.v',
        'rom':base/'model/weights.v','original_rom':base/'model/original-weights.v',
        'manual_sav':areas/'chat-byte-O4.sav',
        'automatic_sav':areas/'chat-byte-O4-automatic.sav',
        'compiler':repo/'build-embedded/share-zero-width-fixed/verilog2plsav',
        'export':areas/'export-summary.json','rtl':root/(name+'-rtl')/'summary.json',
        'native':root/(name+'-saved-replay')/'chat-acceptance-summary.json',
        'automatic_binding':root/(name+'-automatic-binding.json'),
        'clock_budget':root/(name+'-clock-budget.json'),
        'cache_algebra':independent/'partial8/algebra.json',
        'reference_core_clock':independent/'partial8/clocks/summary.json',
        'new_rom_proof':independent/'full-expanded-low2-rom/summary.json',
        'reference_rom_proof':args.reference_rom_proof.resolve()}
    hashes={k:sha(v) for k,v in artifacts.items()}
    reports={k:read(artifacts[k]) for k in ('export','rtl','native','automatic_binding','clock_budget',
        'cache_algebra','reference_core_clock','new_rom_proof','reference_rom_proof')}
    assert all(r['passed'] for r in reports.values())
    assert len(reports['export']['exports'])==1
    area=reports['export']['exports'][0]
    automatic_count=area['automatic']['elements'];manual_count=area['elements']
    assert automatic_count<=10000 and manual_count+2==automatic_count
    assert hashes['compiler']==reports['export']['binary_sha256']==(
        '887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5')
    assert hashes['automatic_sav']==area['automatic_sha256']
    assert hashes['manual_sav']==area['sha256']
    native=reports['native'];rtl=reports['rtl']
    assert native['independent_rtl_summary_sha256']==hashes['rtl']
    assert native['oracle_sha256']==rtl['oracle_sha256']==reports['clock_budget']['oracle_sha256']
    for role,suffix in (('physical_weights','/model/weights.json'),('core','/chat_lm.v'),('rom','/model/weights.v')):
        bound(rtl,suffix,hashes[role])
    replay=next(r for r in native['saved_hardware'] if r['save_sha256']==hashes['manual_sav'])
    assert replay['passed'] and replay['complete_sav_elements']==manual_count
    auto=reports['automatic_binding']
    assert auto['manual_sha256']==hashes['manual_sav'] and auto['automatic_sha256']==hashes['automatic_sav']
    assert auto['native_acceptance_sha256']==hashes['native']
    assert auto['automatic_elements']==automatic_count and auto['manual_elements']==manual_count
    algebra,clock=reports['cache_algebra'],reports['reference_core_clock']
    assert algebra['cache_rows']==clock['cache_rows']==8
    for report in (algebra,clock):
        bound(report,'/chat_lm.v',hashes['core'])
        bound(report,'/model/weights.json',hashes['physical_weights'])
    old_rom=next(v for k,v in clock['sources_sha256'].items() if k.endswith('/model/weights.v'))
    original_sha=hashes['original_rom']
    for key in ('new_rom_proof','reference_rom_proof'):
        proof=reports[key]
        assert proof['all_known_pairs_checked']==1024 and proof['all_known_words_checked']==2048
        assert proof['all_four_state_unknown_pairs_checked']==1047552
        assert hashes['physical_weights'] in proof['sources_sha256'].values()
        assert original_sha in proof['sources_sha256'].values()
    assert hashes['rom'] in reports['new_rom_proof']['sources_sha256'].values()
    assert old_rom in reports['reference_rom_proof']['sources_sha256'].values()
    assert reports['clock_budget']['core_proof_sha256']==hashes['reference_core_clock']
    assert reports['clock_budget']['first_output_valid_cycles']==clock['first_output_valid_cycles']==498
    assert reports['clock_budget']['output_token_cycles']==clock['output_token_interval_cycles']==426
    assert hashes=={k:sha(v) for k,v in artifacts.items()}
    summary={'passed':True,'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'scope':'Physical Q4 baseline hardware only; final logical model binding and heldout quality selection remain separate',
        'variant':name,'area_limit':10000,'whole_automatic_sav_components':automatic_count,
        'whole_manual_sav_components':manual_count,'input_token_cycles':178,
        'first_output_valid_cycles':498,'steady_and_warm_output_token_cycles':426,
        'core_byte_identical_to_reference_clock_proof':True,
        'both_paired_roms_exhaustively_equivalent_to_same_original_for_all_four_state_addresses':True,
        'reference_clock_proof_reused_via_exact_ROM_equivalence':True,
        'actual_native_manual_sav_replayed_phases':replay['compared_phases'],
        'automatic_sav_proof_scope':auto['proof_scope'],
        'artifacts':{k:{'path':os.path.relpath(v,out.parent),'sha256':hashes[k]} for k,v in artifacts.items()},
        'source_sha256':sha(Path(__file__).resolve()),
        'new_model_weights_promoted':False,'repository_default_modified':False}
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({'passed':True,'manifest':str(out),'sha256':sha(out),
        'whole_automatic_sav_components':automatic_count,'steady_output_token_cycles':426},indent=2))


if __name__=='__main__':
    main()
