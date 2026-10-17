#!/usr/bin/env python3
"""Bind frozen round2 JSONs to genuine complete-SAV proofs before evaluation."""
import argparse,datetime,hashlib,json,os,subprocess
from pathlib import Path

EXPECTED={2047:'57f1b7040dd52517d578f79c1b278f5eb0b7e1b2aad075589ad5c0220af34fd4',
          2048:'c3102ca84a7da288715c51740d1971e5e0dc629b8a4087acd2b53acf1e41ada4'}
COMPILER='887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--training-run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    repo,run,out=(p.resolve() for p in (args.repo,args.training_run,args.output))
    assert not out.exists(),'Preserve earlier hardware-gate receipts'
    out.mkdir(parents=True)
    binary=repo/'build-embedded/share-zero-width-fixed/verilog2plsav'
    assert sha(binary)==COMPILER
    helper=repo/'test/0035.chat_llm/hardwired/debug/bind_model_to_proven_hardware.py'
    def relative(p):return os.path.relpath(p,out)
    candidates=[]
    for seed,specs in (
        (2047,(('minimum','round2-accepted-h16-int5-q4-factored-rom','round2-accepted-h16-int5-q4-factored-rom','conditional-round2-q4-factored-serial',8858,878),
               ('faster','round2-accepted-h16-int5-q4-paired-mac2-bias-low3','round2-accepted-h16-int5-q4-paired-mac2-bias-low3','conditional-round2-q4-paired-bias-serial',9401,498))),
        (2048,(('minimum','round2-initial-h16-int6-q5-factored-rom-v2','round2-initial-h16-int6-q5-factored-rom','conditional-round2-q5-factored-v2-serial-extended',8861,878),))):
        weights=run/f'student-{seed}/weights.json'
        assert sha(weights)==EXPECTED[seed]
        variants=[]
        for name,source_name,area_name,proof_name,count,cycles in specs:
            source=repo/'build-embedded'/source_name
            base=source/'test/0035.chat_llm'
            area_root=repo/'build-embedded'/area_name
            area_summary=area_root/'whole-sav/export-summary.json'
            core_proof=repo/'build-embedded/chat-16g-proofs'/proof_name/'summary.json'
            native_proof=source/'saved-replay/chat-acceptance-summary.json'
            equivalence=out/f'student-{seed}-{name}-exact-model-binding.json'
            command=['python3',str(helper),'--new-weights',str(weights),
                '--proven-weights',str(base/'model/weights.json'),'--core',str(base/'chat_lm.v'),
                '--rom',str(base/'model/weights.v'),'--export-summary',str(area_summary),
                '--core-proof',str(core_proof),'--native-proof',str(native_proof),'--output',str(equivalence)]
            done=subprocess.run(command,capture_output=True,text=True,timeout=60)
            (out/f'student-{seed}-{name}-binding.log').write_text(done.stdout+done.stderr)
            assert done.returncode==0,done.stdout+done.stderr
            binding=read(equivalence);exported=read(area_summary);area=exported['exports'][0]
            assert binding['passed'] and binding['automatic_elements']==count<=10000
            assert binding['output_token_cycles']==cycles
            sav=area_root/'whole-sav/chat-byte-O4-automatic.sav'
            assert sha(sav)==area['automatic_sha256']
            assert exported['binary_sha256']==COMPILER
            variants.append({'name':name,'whole_sav_components':count,
                'manual_sav_components':area['elements'],'output_token_cycles':cycles,
                'sav_path':relative(sav),'sav_sha256':sha(sav),
                'core_path':relative(base/'chat_lm.v'),'core_sha256':sha(base/'chat_lm.v'),
                'binary_path':relative(binary),'binary_sha256':COMPILER,
                'equivalence_report_path':relative(equivalence),'equivalence_report_sha256':sha(equivalence),
                'equivalence_passed':True,'rom_path':relative(base/'model/weights.v'),
                'rom_sha256':sha(base/'model/weights.v'),
                'independent_core_proof_path':relative(core_proof),'independent_core_proof_sha256':sha(core_proof),
                'native_actual_manual_sav_proof_path':relative(native_proof),'native_actual_manual_sav_proof_sha256':sha(native_proof),
                'automatic_clock_scope':'Same separately proven native ideal square source/threshold bridge; full neural native replay uses the manual digital-clock SAV',
                'all_integer_tensors_identical_to_proven_model':True})
        candidates.append({'seed':seed,'weights_path':relative(weights),'weights_sha256':sha(weights),'variants':variants})
    summary={'passed':True,'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'scope':'Frozen validation-selected checkpoint JSONs bound to actual whole SAV area and exact model/core/ROM/native proofs; no heldout evaluation performed',
        'compiler_sha256':COMPILER,'area_limit':10000,'candidates':candidates,
        'new_learned_integer_values_promoted':False,'heldout_evaluation_not_started_by_this_gate':True,
        'source_sha256':sha(Path(__file__).resolve()),'binding_source_sha256':sha(helper)}
    path=out/'area-manifest.json'
    path.write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({'passed':True,'manifest':str(path),'manifest_sha256':sha(path),
        'candidates':[{'seed':row['seed'],'weights_sha256':row['weights_sha256'],
            'variants':[(v['name'],v['whole_sav_components'],v['output_token_cycles']) for v in row['variants']]} for row in candidates]},indent=2))


if __name__=='__main__':main()
