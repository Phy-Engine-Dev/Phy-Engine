#!/usr/bin/env python3
"""Seal the already verified ultra-tiny product; no synthesis or training."""
import argparse
import datetime
import hashlib
import json
import shutil
from pathlib import Path
from linux_resource import require_shared16

WEIGHTS='87133a11b6e5292996ac94d78eaf04d68c349965acaf28c10771fffa4809a96b'
CORE='3bf84ec0fce147a87f908ff8fe161fd45e1ec9f3a5451d4b2e6ff0aa5e5ab1d1'
ROM='184e8cc90c88601fa980ace4d6aefe6bf50ee64671781ade36cf86b66ebe11af'
COMPILER='887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5'
LIBRARY='f061761c5d3462baea5c492bfbba3e3927c4087044005871369b45905307fc0e'
MANUAL='1b627318a8649134decc5ac49b288797fa54e7bdd139405cef8952ac5426fad0'
AUTO='1f96e4179fa551488bc556993ab4193509f87146f514e7bd1730d851ed40bea1'
SEALED={'training-001/validation-selection.json':'cbf09a5543439ac011026aa93c1ac500a22d7e2b3c5c7be43277717ba0bf6b08',
 'evaluation-001/evaluation-report.json':'d4a3e56e594c7933e0b83e74fdd828d67dfb7db5dbe55312c31e16f26f172100',
 'verification-final/summary.json':'f5ded6b5dc481146db29e3590242bf8057ac393730a0ceef8b0f1df03cb6851c',
 'final-rtl/summary.json':'232065584bd40b7f93a77f638b18f828cb04968f7635031be35dbb4229ed029f',
 'final-saved/chat-acceptance-summary.json':'3cf8f490fda2698ef7bd2706dc8a6b894db9677989015f4361d2c752f01ce3f4',
 'area-final-001/export-summary.json':'2e7d58e6bbad6d569ac9e9dc6abf4291ac8e54aabe03455ca7bfbd1c320c2ba3'}


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text())
def snapshot(root):return {str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file()}
def copy(a,b):
    b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(a,b);assert sha(a)==sha(b)
def count(path):return len(json.loads(read(path)['Experiment']['StatusSave'])['Elements'])
def bound_sources(report,repo):
    for name,digest in report.get('sources_sha256',{}).items():
        path=Path(name)
        if name.startswith('/workspace/'):path=repo/name[len('/workspace/'):]
        assert sha(path)==digest,'Immutable proof source drift: '+name


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--binary-root',type=Path,required=True)
    parser.add_argument('--licenses',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();resource=require_shared16()
    repo,binroot,license_root,out=(p.resolve() for p in (args.repo,args.binary_root,args.licenses,args.output))
    assert not out.exists(),'Preserve every previous product and failed stage'
    base=repo/'test/0037.chat_ultratiny';run=base/'run-artifacts-20261014'
    assert (base/'README.md').is_file()
    for name,digest in SEALED.items():assert sha(run/name)==digest,name
    train=read(run/'training-001/training-report.json');select=read(run/'training-001/validation-selection.json')
    evaluate=read(run/'evaluation-001/evaluation-report.json');math=read(run/'verification-final/summary.json')
    rtl=read(run/'final-rtl/summary.json');native=read(run/'final-saved/chat-acceptance-summary.json')
    export=read(run/'area-final-001/export-summary.json')
    assert all(x['passed'] for x in (train,evaluate,math,rtl,native,export))
    assert train['sources_unchanged'] and train['heldout_evaluation_not_started']
    assert 300<=train['actual_optimizer_seconds']<301 and train['optimizer_steps']==28827
    assert select['choice_frozen_before_heldout'] and select['weights_sha256']==WEIGHTS
    assert evaluate['choice_frozen_before_heldout'] and evaluate['selection_sha256']==SEALED['training-001/validation-selection.json']
    for report in (evaluate,math,rtl,native):assert report['weights_sha256']==WEIGHTS
    assert sha(base/'model/training-summary.json')=='1af9196a6773e6a40fd1aea2a9cad4376268d8ea1c6c39859d4b9168f2f00674'
    for path,digest in ((base/'model/weights.json',WEIGHTS),(run/'training-001/weights.json',WEIGHTS),
                        (base/'tiny_core.v',CORE),(base/'model/weights.v',ROM)):
        assert sha(path)==digest
    for report in (train,math,rtl):bound_sources(report,repo)
    for name,digest in native['frozen_artifacts'].items():assert sha(Path(name))==digest,name
    assert native['core_sha256']==rtl['core_sha256']==CORE and native['rom_sha256']==rtl['rom_sha256']==ROM
    assert native['compiler_sha256']==export['binary_sha256']==COMPILER
    assert native['export_summary_sha256']==SEALED['area-final-001/export-summary.json']
    assert native['independent_rtl_summary_sha256']==SEALED['final-rtl/summary.json']
    assert sha(run/'final-rtl/tiny-oracle.jsonl')==native['oracle_sha256']==rtl['oracle_sha256']
    timing=rtl['core_timing'];assert native['core_timing']==timing
    assert (timing['encoder_cycles'],timing['generate_to_valid_cycles'],timing['output_token_interval_cycles'],timing['previous_accept_to_valid_cycles'])==(22,102,102,101)
    saves=run/'area-final-001';manual=saves/'chat-ultratiny-O4.sav';automatic=saves/'chat-ultratiny-O4-automatic.sav'
    assert sha(manual)==MANUAL and sha(automatic)==AUTO
    assert count(manual)==4388 and count(automatic)==4390<5000
    replay=next(r for r in native['saved_hardware'] if r['save_sha256']==MANUAL)
    assert replay['passed'] and (replay['compared_phases'],replay['defined_control_bit_checks'],replay['physical_display_bit_checks'])==(7743,108388,1408)
    auto=next(r for r in native['automatic_binding'] if r['automatic_sha256']==AUTO)
    assert auto['passed'] and auto['manual_sha256']==MANUAL and auto['all_other_elements_and_wires_identical']
    assert (auto['unchanged_elements_compared'],auto['original_wires_compared'])==(4387,9068)
    assert native['fresh_native_clock_bridge']['passed']
    for name,digest in {'verilog2plsav':COMPILER,'saved_chat_sim':native['runner_sha256'],
                       'chat_clock_bridge':'177947bd297d8243b6ef0ba5670f21b3d016390ff12a5749936fe97cbf967255',
                       'libphyengine.so':LIBRARY}.items():
        assert sha(binroot/name)==digest,name
    assert sha(repo/'build-embedded/libphyengine.so')==LIBRARY,'Actual native replay library drift'
    dependencies=('train_model_torch.py','finetune_context_torch.py','train_model.py',
                  'model/corpus.tsv','hardwired/distillation/resource_guard.py',
                  'hardwired/distillation/create_training_cgroup.py','saved_chat_sim.cpp','clock_bridge.cpp')
    assert all((repo/'test/0035.chat_llm'/name).is_file() for name in dependencies),'Missing mandatory source dependency'
    assert license_root.is_dir()
    source_files=[p for p in sorted(base.rglob('*')) if p.is_file() and not any(
        part in ('run-artifacts-20261014','prepare','__pycache__','.cache') or part.startswith('prepare-fixture-')
        for part in p.relative_to(base).parts)]
    assert all(p.suffix not in ('.pt','.pth','.safetensors','.pyc') for p in source_files)
    before={str(p):sha(p) for p in source_files}
    protected={str(p):sha(p) for p in (repo/'test/0035.chat_llm/chat_lm.v',repo/'test/0035.chat_llm/model/weights.json',repo/'test/0035.chat_llm/model/weights.v')}
    # No functional test is run by this packager.
    out.mkdir(parents=True)
    for path in source_files:copy(path,out/'source/test/0037.chat_ultratiny'/path.relative_to(base))
    for path in (manual,automatic):copy(path,out/path.name)
    for name in ('verilog2plsav','saved_chat_sim','chat_clock_bridge','libphyengine.so'):copy(binroot/name,out/'bin/linux-x86_64'/name)
    shutil.copytree(license_root,out/'licenses')
    for name in dependencies:
        copy(repo/'test/0035.chat_llm'/name,out/'source/test/0035.chat_llm'/name)
    for group in ('training-001','evaluation-001','verification-final','final-rtl','final-saved'):
        for path in sorted((run/group).rglob('*')):
            if path.is_file() and path.suffix in ('.json','.jsonl','.log','.v','.md','.sh'):
                copy(path,out/'receipts'/group/path.relative_to(run/group))
    training_receipts=run/'training-receipts-001'
    assert training_receipts.is_dir()
    assert not any(p.suffix in ('.pt','.pth','.safetensors') for p in training_receipts.rglob('*') if p.is_file())
    shutil.copytree(training_receipts,out/'receipts/training-receipts-001')
    copy(run/'area-final-001/export-summary.json',out/'receipts/export-summary.json')
    for path in sorted(run.glob('*.json')):copy(path,out/'receipts/resources'/path.name)
    copy(base/'README.md',out/'README.md')
    summary={'passed':True,'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
      'automatic_elements':4390,'manual_elements':4388,'automatic_sha256':AUTO,'manual_sha256':MANUAL,
      'weights_sha256':WEIGHTS,'core_sha256':CORE,'rom_sha256':ROM,'compiler_sha256':COMPILER,
      'actual_native_linked_library_sha256':LIBRARY,
      'core_timing':timing,'actual_optimizer_seconds':train['actual_optimizer_seconds'],
      'selected_checkpoint_optimizer_seconds':select['selected_checkpoint_optimizer_seconds'],
      'quality':{k:{z:v for z,v in evaluate['reports'][k].items() if z!='outputs'} for k in ('test','legacy_holdout')},
      'quality_scope':'Small character neural demonstration; reduced quality is accepted for the element/cycle target.',
      'manual_native_phases':7743,'automatic_proof_scope':native['proof_scope'],
      'selection_frozen_before_heldout':True,'sealed_receipt_sha256':SEALED,
      'packaging_resource':resource,'packaging_tool_sha256':sha(Path(__file__).resolve()),
      'source_paths':{'core':'source/test/0037.chat_ultratiny/tiny_core.v','weights':'source/test/0037.chat_ultratiny/model/weights.json'},
      'no_functional_tests_or_training_run_by_packager':True,'old_0035_default_unchanged':True}
    (out/'release-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    assert all(sha(Path(p))==digest for p,digest in before.items())
    assert all(sha(Path(p))==digest for p,digest in protected.items())
    assert count(out/manual.name)==4388 and count(out/automatic.name)==4390
    manifest=snapshot(out)
    (out/'SHA256SUMS').write_text(''.join(f'{digest}  {name}\n' for name,digest in sorted(manifest.items())))
    assert all(sha(out/name)==digest for name,digest in manifest.items())
    assert set(snapshot(out))==set(manifest)|{'SHA256SUMS'}
    print(json.dumps({'passed':True,'product':str(out),'files':len(manifest)+1,
      'bytes':sum(p.stat().st_size for p in out.rglob('*') if p.is_file()),
      'manifest_sha256':sha(out/'SHA256SUMS')},indent=2))


if __name__=='__main__':main()
