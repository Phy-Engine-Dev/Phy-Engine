#!/usr/bin/env python3
"""Add exact round2 package metadata/bindings, leaving final sealing to root."""
import argparse,hashlib,json,shutil
from pathlib import Path

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def copy(a,b):
    b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(a,b);assert sha(a)==sha(b)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--bundle',type=Path,required=True)
    args=parser.parse_args();repo,bundle=(p.resolve() for p in (args.repo,args.bundle))
    assert bundle.exists() and not (bundle/'SHA256SUMS').exists()
    protected={str(p):sha(p) for p in (repo/'test/0035.chat_llm/chat_lm.v',repo/'test/0035.chat_llm/model/weights.json',repo/'test/0035.chat_llm/model/weights.v')}
    summary=read(bundle/'release-summary.json')
    for variant in summary['variants']:
        role=variant['name'];base=bundle/'source'/role/'test/0035.chat_llm'
        model=base/'model';receipt=bundle/'receipts'/role
        previous_metadata=model/'metadata.json'
        archive=bundle/'provenance'/f'{role}-before-rom-transform-model-metadata.json'
        if previous_metadata.exists():
            assert not archive.exists();copy(previous_metadata,archive)
        previous_arch=read(receipt/'architecture.json')
        copy(receipt/'architecture.json',bundle/'provenance'/f'{role}-before-final-package-architecture.json')
        weights=read(model/'weights.json')
        core_sha,rom_sha,weights_sha=(sha(p) for p in (base/'chat_lm.v',model/'weights.v',model/'weights.json'))
        assert core_sha==variant['core_sha256'] and rom_sha==variant['rom_sha256'] and weights_sha==variant['model_sha256']
        metadata={'kind':'Proven dense H16 conditional chat circuit','hidden':16,
            'weight_bits':weights['weight_bits'],'weight_fraction_bits':weights['weight_fraction_bits'],
            'weight_scale':weights['weight_scale'],'hidden_scale':weights['hidden_scale'],
            'accumulator_bits':16,'source_model_sha256':weights_sha,'weights_sha256':weights_sha,
            'core_sha256':core_sha,'rom_sha256':rom_sha,'original_rom_sha256':sha(model/'original-weights.v'),
            'logical_original_rom_words':1614,'padded_original_rom_words':2048,'unreachable_zero_output_control_words':34,
            'fused_output_argmax':True,'fused_output_bias':role=='faster',
            'paired_multiplier_count':2 if role=='faster' else 1,
            'physical_rom_pair_words':1024 if role=='faster' else None,
            'input_token_cycles':variant['input_token_cycles'],'output_token_interval_cycles':variant['output_token_cycles'],
            'complete_automatic_elements':variant['automatic_elements'],'complete_manual_elements':variant['manual_elements'],
            'coefficients_unchanged':True,'derived_package_metadata_only':True}
        previous_metadata.write_text(json.dumps(metadata,indent=2)+'\n')
        if role=='faster':
            pair=repo/'results/chat-gpu-training-20261014/distillation-16g-20261014/paired-rom-probe-20261014/weights-pair-low3.v.pair.json'
            copy(pair,model/'weights.v.pair.json')
        else:
            assert read(model/'weights.v.factor.json')['rom_sha256']==rom_sha
        sidecar={name:sha(model/name) for name in ('weights.json','weights.v','original-weights.v','metadata.json')}
        sidecar['weights.v.pair.json' if role=='faster' else 'weights.v.factor.json']=sha(model/('weights.v.pair.json' if role=='faster' else 'weights.v.factor.json'))
        (model/'source-sha256.json').write_text(json.dumps(sidecar,indent=2)+'\n')
        (receipt/'architecture.json').write_text(json.dumps(metadata,indent=2)+'\n')
        root=bundle/'source'/role
        source_manifest={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file()}
        (receipt/'source-manifest.json').write_text(json.dumps(source_manifest,indent=2)+'\n')
    gate=repo/'results/chat-gpu-training-20261014/distillation-16g-20261014/conditional-round2-hardware-gate-001'
    assert read(gate/'area-manifest.json')['passed']
    for p in gate.iterdir():
        if p.is_file():copy(p,bundle/'receipts/hardware-gate'/p.name)
    run=repo/'results/chat-gpu-training-20261014/distillation-16g-20261014/conditional-round2-run-001'
    for seed in (2047,2048):copy(run/f'student-{seed}/weights.json',bundle/f'receipts/hardware-gate/frozen-trained-files/student-{seed}-weights.json')
    summary['frozen_round2_hardware_gate']='receipts/hardware-gate/area-manifest.json'
    summary['frozen_round2_hardware_gate_sha256']=sha(gate/'area-manifest.json')
    summary['trained_integer_model_math_unchanged']=True
    (bundle/'release-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    for name in ('create_round2_hardware_gate.py','finalize_round2_package_metadata.py','stage_round2_release.py'):
        copy(repo/'test/0035.chat_llm/hardwired/debug'/name,bundle/'tools/hardwired/debug'/name)
    assert all(sha(Path(p))==h for p,h in protected.items())
    assert not (bundle/'SHA256SUMS').exists()
    print(json.dumps({'passed':True,'bundle':str(bundle),'final_manifest_pending':True,
        'minimum_model_metadata_sha256':sha(bundle/'source/minimum/test/0035.chat_llm/model/metadata.json'),
        'faster_model_metadata_sha256':sha(bundle/'source/faster/test/0035.chat_llm/model/metadata.json'),
        'final_hardware_gate_sha256':sha(gate/'area-manifest.json')},indent=2))


if __name__=='__main__':main()
