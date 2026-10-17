#!/usr/bin/env python3
"""Package the sealed round3 cache circuit without changing previous products."""
import argparse
import datetime
import hashlib
import json
import shutil
import sys
from pathlib import Path

COMPILER='887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5'
PHYSICAL='081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc'
LOGICAL='c3102ca84a7da288715c51740d1971e5e0dc629b8a4087acd2b53acf1e41ada4'
CORE='35f3a5739fe5c1bbc78d259761a0fee6b6a6935cc5e80b36d38a979f18506515'
ROM='39acf81231d2d76d676365716f3db3d7015fc41e5d83160b6aa6bfd853e5d519'
AUTO='5ea1f2a9fa41434d84757e1b4fcd40d0079c74e8cce3849ff5eba679ffbc7a80'
MANUAL='cdced5431a3bc0c3e7406cd8fd0cfb7f93120663cb309b03038242251b4dd830'
AREA='af061876c174a5f1219eac1e8dc280d6d6f82db4ef262ab893c5cb02a7681141'
HARDWARE='41f644ec3e47c803d33557c966da25663737869712c3b62364b035d4ab025035'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def copy(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(source,target)
    assert sha(source)==sha(target),str(source)


def files(root):
    return {str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file()}


def copy_small_receipts(source,target):
    assert source.is_dir(),'Missing mandatory receipt directory: '+str(source)
    allowed={'.json','.jsonl','.log','.md','.py','.sh'}
    for path in sorted(source.rglob('*')):
        if path.is_file() and path.suffix.lower() in allowed and '__pycache__' not in path.parts:
            assert path.stat().st_size<=2*1024**2,'Unexpected large receipt: '+str(path)
            copy(path,target/path.relative_to(source))


def verify_sealed_evidence(source):
    expected=read(source/'SHA256-MANIFEST.json')
    for name,entry in expected.items():
        path=source/name
        assert sha(path)==entry['sha256'] and path.stat().st_size==entry['bytes'],str(path)
    assert set(files(source))==set(expected)|{'SHA256-MANIFEST.json'},'Unsealed evidence file'
    assert all((source/name).stat().st_size<=2*1024**2 for name in expected),'Unexpected large evidence'


def sav_count(path):
    status=read(path)['Experiment']['StatusSave']
    if isinstance(status,str):status=json.loads(status)
    return len(status['Elements'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--prior-bundle',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    assert sys.platform=='linux','Packaging validation must execute on SSH Linux'
    current_cgroup=next(line.split(':',2)[2] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
    resource_path=Path('/sys/fs/cgroup')/current_cgroup.lstrip('/')
    packaging_resource={name:(resource_path/name).read_text().strip() for name in ('memory.max','memory.swap.max','memory.swap.current','memory.events')}
    assert packaging_resource['memory.max']=='17179869184' and packaging_resource['memory.swap.max']=='0','Packaging requires the actual16GiB/no-swap boundary'
    repo,old,out=(p.resolve() for p in (args.repo,args.prior_bundle,args.output))
    assert not out.exists(),'Preserve all prior packages and failed staging directories'
    root=repo/'results/chat-gpu-training-20261014/distillation-16g-20261014'
    hardware=root/'round3-cache-hardware-001'
    restart=root/'round3-restart-20261014-1521'
    training=root/'sequence-round3-run-002'
    evaluation=root/'sequence-round3-evaluation-001'
    source=hardware/'partial8-low2-model/test/0035.chat_llm'
    sealed_training=repo/'test/0035.chat_llm/hardwired/conditional_round3/receipts/20261014-16g'
    sealed_evaluation=repo/'test/0035.chat_llm/hardwired/conditional_round3/receipts/20261014-16g-final-evaluation'
    verify_sealed_evidence(sealed_training)
    verify_sealed_evidence(sealed_evaluation)
    prior_before=files(old)
    expected={name:digest for digest,name in (line.split('  ',1) for line in (old/'SHA256SUMS').read_text().splitlines())}
    assert set(prior_before)==set(expected)|{'SHA256SUMS'},'Prior bundle contains unsealed files'
    assert all(prior_before[name]==digest for name,digest in expected.items())
    protected={str(p):sha(p) for p in (repo/'test/0035.chat_llm/chat_lm.v',
        repo/'test/0035.chat_llm/model/weights.v',repo/'test/0035.chat_llm/model/weights.json')}
    required={source/'chat_lm.v':CORE,source/'model/weights.v':ROM,
        source/'model/weights.json':PHYSICAL,hardware/'partial8-low2-whole-sav/chat-byte-O4.sav':MANUAL,
        hardware/'partial8-low2-whole-sav/chat-byte-O4-automatic.sav':AUTO,
        hardware/'final-area-manifest.json':AREA,repo/'build-embedded/share-zero-width-fixed/verilog2plsav':COMPILER}
    assert all(sha(p)==digest for p,digest in required.items()),'Final source/artifact digest drift'
    physical_manifest=read(hardware/'partial8-low2-hardware-manifest.json')
    assert sha(hardware/'partial8-low2-hardware-manifest.json')==HARDWARE
    for name,artifact in physical_manifest['artifacts'].items():
        assert sha((hardware/artifact['path']).resolve())==artifact['sha256'],'Physical proof dependency drift: '+name
    for candidate in read(hardware/'final-area-manifest.json')['candidates']:
        for variant in candidate['variants']:
            for kind in ('sav','core','binary','equivalence_report'):
                artifact=(hardware/variant[kind+'_path']).resolve()
                assert sha(artifact)==variant[kind+'_sha256'],'Final area proof dependency drift: '+kind
    native=read(hardware/'partial8-low2-saved-replay/chat-acceptance-summary.json')
    automatic=read(hardware/'partial8-low2-automatic-binding.json')
    latency=read(hardware/'partial8-low2-clock-budget.json')
    selection=read(evaluation/'validation-selection.json')
    held=read(evaluation/'final-evaluation/heldout-report.json')
    assert all(r['passed'] for r in (physical_manifest,native,automatic,latency,held))
    for artifact in physical_manifest['artifacts'].values():
        assert sha((hardware/artifact['path']).resolve())==artifact['sha256'],'Physical proof-chain drift'
    assert read(restart/'restart-resource-certificate.json')['passed']
    for proof_dir in ('proof-cpu','proof-v100'):
        for proof in ('forward-proof.json','training-proof.json'):
            assert read(restart/proof_dir/proof)['passed']
    assert selection['selected_seed']==held['selected_seed']==2049
    assert selection['actual_area_manifest_sha256']==AREA and held['choice_frozen_before_any_heldout_evaluation']
    assert not held['selected_has_measured_original_test_improvement']
    selected=next(r for r in held['reports'] if r['kind']=='candidate' and r['seed']==2049)
    assert selected['weights_sha256']==LOGICAL
    test,legacy,teacher=(selected[k] for k in ('independent_test','legacy_holdout','teacher_holdout'))
    assert (test['exact_complete_replies'],test['examples'],test['next_token_correct'],test['next_token_total'])==(18,234,1957,3514)
    assert (legacy['exact_complete_replies'],legacy['examples'],teacher['exact_complete_replies'],teacher['examples'])==(3,5,0,21)
    reports={seed:read(training/f'student-{seed}/training-report.json') for seed in (2049,2050)}
    for seed,report in reports.items():
        assert report['passed'] and 1800<=report['actual_optimizer_seconds']<1801
        assert report['selected_checkpoint_optimizer_seconds']==0 and report['selected_checkpoint_step']==0
        assert sha(training/f'student-{seed}/weights.json')==LOGICAL
        binding=read(restart/f'model-equivalence/seed{seed}-partial8-low2.json')
        auto_binding=read(hardware/f'seed{seed}-automatic-equivalence.json')
        assert binding['passed'] and binding['arithmetic']['total_coefficients']==1614
        assert binding['logical_model_sha256']==LOGICAL and binding['physical_model_sha256']==PHYSICAL
        assert binding['whole_sav_components']==9865
        assert auto_binding['passed'] and auto_binding['whole_sav_components']==9867
        assert auto_binding['automatic_sav_sha256']==AUTO and auto_binding['manual_sav_sha256']==MANUAL
        assert auto_binding['arithmetic_rescale_sha256']==sha(restart/f'model-equivalence/seed{seed}-partial8-low2.json')
        assert auto_binding['automatic_binding_sha256']==sha(hardware/'partial8-low2-automatic-binding.json')
    for stage in (training,evaluation):
        assert read(stage/'pipeline-summary.json')['passed']
        before=read(stage/'source-before.sha256.json')
        assert before==read(stage/'source-after.sha256.json')
        assert all(sha(repo/name)==digest for name,digest in before.items()),'Protected current source/data drift'
        cg=read(stage/'cgroup-final.json')
        for state in (cg,cg['shared_parent']):
            assert state['memory_max']==17179869184 and state['memory_swap_max']==0
            events=dict(line.split() for line in state['memory_events'].splitlines())
            assert events['oom']==events['oom_kill']=='0'
    assert (latency['input_token_cycles'],latency['first_output_valid_cycles'],latency['output_token_cycles'],latency['max_reply_core_cycles'])==(178,498,426,27337)
    assert [t['commit_to_next_turn_ready_cycles'] for t in latency['measured_turns'][:3]]==[3340,6684,4368]
    assert sav_count(hardware/'partial8-low2-whole-sav/chat-byte-O4.sav')==9865
    assert sav_count(hardware/'partial8-low2-whole-sav/chat-byte-O4-automatic.sav')==9867
    for name,current in (('verilog2plsav',repo/'build-embedded/share-zero-width-fixed/verilog2plsav'),
        ('saved_chat_sim',repo/'build-embedded/saved_chat_sim'),('libphyengine.so',repo/'build-embedded/libphyengine.so'),
        ('chat_clock_bridge',repo/'build-embedded/chat_clock_bridge')):
        assert sha(old/'bin/linux-x86_64'/name)==sha(current),'Executable provenance drift: '+name
    # All mandatory evidence is checked before creating the fresh package.
    shutil.copytree(old,out)
    history=out/'provenance/history-round2';history.mkdir(parents=True)
    for name in ('README.md','release-summary.json','SHA256SUMS'):
        shutil.move(out/name,history/name)
    for name in ('hardware-gate','independent-circuits-manifest.json','default-repository-promotion.json'):
        shutil.move(out/'receipts'/name,history/name)
    minimum=out/'alternate-minimum';minimum.mkdir()
    for name in ('chat-byte-O4.sav','chat-byte-O4-automatic.sav'):
        shutil.move(out/name,minimum/name)
        copy(hardware/'partial8-low2-whole-sav'/name,out/name)
    target=out/'source/faster-cached/test/0035.chat_llm'
    for path in sorted(source.rglob('*')):
        if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc':
            copy(path,target/path.relative_to(source))
    copy(hardware/'partial8-low2-model/architecture.json',out/'source/faster-cached/architecture.json')
    copy(training/'student-2049/weights.json',out/'source/faster-cached/logical-model/weights.json')
    copy_small_receipts(training,out/'training-sequence-round3/training')
    copy_small_receipts(evaluation,out/'training-sequence-round3/evaluation')
    shutil.copytree(sealed_training,out/'training-sequence-round3/sealed-training-evidence')
    shutil.copytree(sealed_evaluation,out/'training-sequence-round3/sealed-evaluation-evidence')
    copy_small_receipts(restart,out/'receipts/restart16')
    for path in sorted(hardware.glob('*.json')):
        copy(path,out/'receipts/cache-screen'/path.name)
    for a,b in ((hardware/'partial8-low2-whole-sav/export-summary.json','export-summary.json'),
        (hardware/'partial8-low2-rtl/summary.json','rtl-summary.json'),
        (hardware/'partial8-low2-saved-replay/chat-acceptance-summary.json','saved-acceptance.json'),
        (hardware/'partial8-low2-automatic-binding.json','automatic-binding.json'),
        (hardware/'partial8-low2-automatic-binding-native-clock-bridge.json','native-clock-bridge.json'),
        (hardware/'partial8-low2-clock-budget.json','latency.json'),
        (hardware/'partial8-low2-hardware-manifest.json','physical-hardware-manifest.json'),
        (hardware/'final-area-manifest.json','final-area-manifest.json')):
        copy(a,out/'receipts/faster-cached'/b)
    copy(root/'paired-rom-probe-20261014/proof-low3/summary.json',out/'receipts/faster-cached/reference-low3-rom-proof.json')
    workflow=out/'workflow/test/0035.chat_llm/hardwired'
    dependency_map=read(training/'source-before.sha256.json')
    for name,digest in dependency_map.items():
        assert sha(repo/name)==digest,'Workflow dependency drift: '+name
        copy(repo/name,out/'workflow'/name)
    copy(repo/'test/0035.chat_llm/train_model.py',out/'workflow/test/0035.chat_llm/train_model.py')
    for path in sorted((repo/'test/0035.chat_llm/hardwired/conditional_round3').iterdir()):
        if path.is_file() and path.suffix in ('.py','.md','.json'):
            copy(path,workflow/'conditional_round3'/path.name)
    for name in ('prove_sequence_forward.py','prove_sequence_training.py','diagnose_round3_trainval.py'):
        copy(repo/'test/0035.chat_llm/hardwired/verification'/name,out/'tools/verification'/name)
    helpers=('generate_cached_context_core.py','generate_quotient_context_core.py',
        'generate_quotient_expanded_context_core.py','generate_partial_quotient_context_core.py',
        'prove_context_quotient.py','prove_partial_context_quotient.py',
        'observe_cached_core_clocks.py','observe_partial_cached_core_clocks.py',
        'stage_paired_rom_variant.py','prove_automatic_save_binding.py','seal_cached_hardware_manifest.py',
        'run_shared16_native.py','prove_exact_model_rescale.py','package_sequence_release.py')
    for name in helpers:
        copy(repo/'test/0035.chat_llm/hardwired/debug'/name,out/'tools/hardwired/debug'/name)
        copy(repo/'test/0035.chat_llm/hardwired/debug'/name,workflow/'debug'/name)
    copy(repo/'test/0035.chat_llm/hardwired/verification/verify_hardwired.py',out/'tools/hardwired/verification/verify_hardwired.py')
    (out/'workflow/source-current-manifest.json').write_text(json.dumps(files(out/'workflow'),indent=2)+'\n')
    source_map=files(out/'source/faster-cached')
    (out/'receipts/faster-cached/source-manifest.json').write_text(json.dumps(source_map,indent=2)+'\n')
    summary={'passed':True,'release_sealed':True,'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'main_variant':'faster-cached','automatic_elements':9867,'manual_elements':9865,
        'input_token_cycles':178,'cold_first_output_cycles':498,'steady_and_warm_output_token_cycles':426,
        'max_visible_characters':63,'max_core_clocks_including_eos':27337,
        'latency':latency['measured_turns'],'nominal_clock_hz':20000,
        'simulation_clock_seconds_are_not_physicslab_wall_time':True,
        'automatic_sha256':AUTO,'manual_sha256':MANUAL,'compiler_sha256':COMPILER,
        'core_sha256':CORE,'rom_sha256':ROM,'physical_weights_sha256':PHYSICAL,'logical_weights_sha256':LOGICAL,
        'artifact_paths':{'automatic_sav':'chat-byte-O4-automatic.sav','manual_sav':'chat-byte-O4.sav',
            'core':'source/faster-cached/test/0035.chat_llm/chat_lm.v',
            'rom':'source/faster-cached/test/0035.chat_llm/model/weights.v',
            'physical_weights':'source/faster-cached/test/0035.chat_llm/model/weights.json',
            'logical_weights':'source/faster-cached/logical-model/weights.json',
            'compiler':'bin/linux-x86_64/verilog2plsav','native_manual_proof':'receipts/faster-cached/saved-acceptance.json',
            'automatic_binding':'receipts/faster-cached/automatic-binding.json',
            'selected_exact_model_binding':'receipts/restart16/model-equivalence/seed2049-partial8-low2.json',
            'final_area_manifest':'receipts/faster-cached/final-area-manifest.json',
            'selection':'training-sequence-round3/evaluation/validation-selection.json',
            'heldout_report':'training-sequence-round3/evaluation/final-evaluation/heldout-report.json'},
        'training_workers_actual_optimizer_seconds':{str(seed):r['actual_optimizer_seconds'] for seed,r in reports.items()},
        'selected_seed':2049,'selected_checkpoint_step':0,'selected_checkpoint_optimizer_seconds':0,
        'model_math_unchanged':True,'model_quality_improved':False,
        'original_test':{'exact':18,'examples':234,'next_token_correct':1957,'next_token_total':3514},
        'legacy_holdout':{'exact':3,'examples':5},'teacher_holdout':{'exact':0,'examples':21},
        'selection_frozen_before_heldout_evaluation':True,'final_area_manifest_sha256':AREA,
        'sealed_training_evidence_manifest_sha256':sha(sealed_training/'SHA256-MANIFEST.json'),
        'sealed_evaluation_evidence_manifest_sha256':sha(sealed_evaluation/'SHA256-MANIFEST.json'),
        'automatic_clock_proof_scope':automatic['proof_scope'],'native_manual_compared_phases':36525,
        'training_and_tests_shared_memory_max':17179869184,'memory_swap_max':0,
        'packaging_resource':packaging_resource,'packaging_cgroup':str(resource_path),
        'old_alternates':[{'directory':'alternate-minimum','automatic_elements':8858,'output_token_cycles':878},
            {'directory':'alternate-faster','automatic_elements':9401,'output_token_cycles':498}],
        'prior_product_manifest_sha256':prior_before['SHA256SUMS'],
        'repository_default_unchanged':True,'new_neural_model_values_promoted':False,
        'immutable_generic_evaluator_pending_field_scope':'The original generic evaluator keeps its pending field. This release independently binds the final complete SAV area and equivalence before heldout evaluation.',
        'sha256_manifest':'SHA256SUMS','packaging_source_sha256':sha(Path(__file__).resolve())}
    (out/'release-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (out/'README.md').write_text('''# 第三轮极小聊天电路

主文件 chat-byte-O4-automatic.sav 共 9867 个元件；手动测试时钟文件 chat-byte-O4.sav 共 9865 个元件。
输入使用原生 8 位输入，输出为 8 列×4 行的原生 8 位显示；支持 scroll_up/down 查看历史。
输入 ASCII 小写字母或空格32，等待 ready 后脉冲 char_commit 并释放；Enter 为10或13。
启动时将 rst_n 置0并等待几次时钟，再置1。自动版使用20kHz方波；手动版 clk 由测试或外部时钟驱动。

缓存前8行提示上下文投影，乘法器成对复用，系数ROM使用完全等价的分解。输入字符需要178时钟，
新上下文首个输出需要498时钟，随后及缓存复用时每个输出需要426时钟。含EOS且持续ready时，
63个可见字符核心上限为27337时钟，20kHz下名义1.36685秒。hi/hello/bye 的 Enter 到下一轮ready
实测为3340/6684/4368时钟（0.167/0.3342/0.2184名义秒）；这是仿真时钟时间，不是PhysicsLab实际运行时间。

两张V100分别实际优化训练1800秒，最终验证选择仍为checkpoint0；七组共1614个系数均为原Q4模型的
精确Q5两倍表示，模型计算和能力没有提升。测试完整回答18/234、字符1957/3514，legacy 3/5，teacher 0/21。
最终模型先按训练/验证及实际面积冻结选择，再打开留出测试。本轮训练、评价和电路验证全部在SSH Linux的
共享16GiB、无swap cgroup中完成，记录的OOM计数为0。原接受模型及仓库默认未改。

完整手动SAV已逐阶段回放36525阶段，控制和显示均匹配RTL。自动版逐元素、逐导线证明与手动版整个逻辑
网络恒等，仅替换时钟驱动并新增两个元件；原生方波、阈值桥和真实JK负载另有测试。
这些证明不是整个自动版神经电路的完整模拟瞬态回放。receipts/faster-cached/、receipts/restart16/ 和
receipts/cache-screen/ 保存全部计算、协议、ROM四态地址、实际SAV、时钟及精确模型重缩放证明链。

alternate-minimum/ 保留旧8858元件、878时钟版本；alternate-faster/ 保留旧9401元件、498时钟版本。
source/faster-cached/ 保存当前Verilog、物理Q4 JSON和等价逻辑Q5 JSON。training-sequence-round3/ 保存本轮训练
与最终评价。训练再现以workflow/为仓库根目录，保留完整源程序和小型输入数据依赖树；电路验证显式传入
source/faster-cached/与receipts/的证据路径。tools/保存归档脚本，其默认路径仍按原仓库布局解释，
请结合workflow路径和脚本显式参数使用。bin/linux-x86_64/verilog2plsav 是包含Yosys的单个编译器可执行，
SHA为887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5；licenses/ 保留对应许可。
旧版README、summary和清单保存在provenance/history-round2/，旧包没有改动。SHA256SUMS列出新包每个文件的SHA256。
通用评价器原始报告仍保留历史pending字段，最终面积和等价证明已由本包的final-area-manifest单独完成并绑定。
''')
    assert files(old)==prior_before,'Prior package drift'
    assert all(sha(Path(p))==digest for p,digest in protected.items()),'Repository default drift'
    verify_sealed_evidence(out/'training-sequence-round3/sealed-training-evidence')
    verify_sealed_evidence(out/'training-sequence-round3/sealed-evaluation-evidence')
    assert (sav_count(out/'chat-byte-O4.sav'),sav_count(out/'chat-byte-O4-automatic.sav'))==(9865,9867)
    assert sha(out/'source/faster-cached/test/0035.chat_llm/chat_lm.v')==CORE
    assert sha(out/'source/faster-cached/test/0035.chat_llm/model/weights.v')==ROM
    assert not any(p.suffix.lower() in ('.pt','.pth','.safetensors') for p in out.rglob('*') if p.is_file())
    manifest=files(out)
    assert 'SHA256SUMS' not in manifest
    (out/'SHA256SUMS').write_text(''.join(f'{digest}  {name}\n' for name,digest in sorted(manifest.items())))
    assert all(sha(out/name)==digest for name,digest in manifest.items())
    assert set(files(out))==set(manifest)|{'SHA256SUMS'}
    print(json.dumps({'passed':True,'bundle':str(out),'files_in_manifest':len(manifest),
        'total_files':len(manifest)+1,'total_bytes':sum(p.stat().st_size for p in out.rglob('*') if p.is_file()),
        'sha256sums_sha256':sha(out/'SHA256SUMS'),'automatic_sha256':AUTO,
        'repository_and_prior_product_unchanged':True},indent=2))


if __name__=='__main__':
    main()
