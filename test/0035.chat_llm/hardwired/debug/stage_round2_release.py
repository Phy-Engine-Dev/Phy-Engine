#!/usr/bin/env python3
"""Stage proven round2 circuits without sealing a training/product manifest."""
import argparse,datetime,hashlib,json,shutil
from pathlib import Path

COMPILER='887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5'
MODEL='081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def copy(a,b):
    b.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(a,b)
    assert sha(a)==sha(b)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--prior-bundle',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    repo,old,out=(p.resolve() for p in (args.repo,args.prior_bundle,args.output))
    assert not out.exists(),'Preserve all previous products and staging directories'
    prior_manifest=(old/'SHA256SUMS').read_text()
    for line in prior_manifest.splitlines():
        digest,name=line.split('  ',1)
        assert sha(old/name)==digest
    prior_manifest_sha=sha(old/'SHA256SUMS')
    assert sha(repo/'build-embedded/share-zero-width-fixed/verilog2plsav')==COMPILER
    protected={str(p):sha(p) for p in (repo/'test/0035.chat_llm/chat_lm.v',repo/'test/0035.chat_llm/model/weights.json',repo/'test/0035.chat_llm/model/weights.v')}
    assert protected[str(repo/'test/0035.chat_llm/model/weights.json')]==MODEL
    shutil.copytree(old,out)
    provenance=out/'provenance';provenance.mkdir()
    for name in ('SHA256SUMS','release-summary.json','README.md'):
        shutil.move(out/name,provenance/('prior-release-'+name))
    for a,b in (('training-16g','prior-training-16g'),('receipts/training16','receipts/prior-training16'),('receipts/experimental-not-promoted','receipts/prior-experimental-not-promoted')):
        if (out/a).exists():shutil.move(out/a,out/b)
    variants=[]
    scalar=repo/'build-embedded/chat-16g-proofs/conditional-round2-q4-factored-serial/summary.json'
    paired=repo/'build-embedded/chat-16g-proofs/conditional-round2-q4-paired-bias-serial/summary.json'
    for role,name,proof_path,expected_count,expected_clocks in (
        ('minimum','round2-accepted-h16-int5-q4-factored-rom',scalar,8858,878),
        ('faster','round2-accepted-h16-int5-q4-paired-mac2-bias-low3',paired,9401,498)):
        root=repo/'build-embedded'/name
        base=root/'test/0035.chat_llm'
        proof,rtl,native,latency=(read(p) for p in (proof_path,root/'rtl/summary.json',root/'saved-replay/chat-acceptance-summary.json',root/'latency.json'))
        exported=read(root/'whole-sav/export-summary.json');area=exported['exports'][0]
        assert all(x['passed'] for x in (proof,rtl,native,latency))
        assert sha(base/'model/weights.json')==MODEL
        assert area['automatic']['elements']==expected_count and expected_count<=10000
        assert proof['output_token_interval_cycles']==latency['output_token_cycles']==expected_clocks
        assert sha(base/'chat_lm.v') in proof['sources_sha256'].values()
        assert latency['core_proof_sha256']==sha(proof_path)
        assert latency['oracle_sha256']==rtl['oracle_sha256']==native['oracle_sha256']
        assert native['saved_hardware'][0]['save_sha256']==area['sha256']
        target=out/'source'/role
        receipts=out/'receipts'/role
        shutil.rmtree(target);shutil.rmtree(receipts)
        for p in sorted(base.rglob('*')):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':
                copy(p,target/'test/0035.chat_llm'/p.relative_to(base))
        sav_out=out if role=='minimum' else out/'alternate-faster'
        for name in ('chat-byte-O4.sav','chat-byte-O4-automatic.sav'):
            copy(root/'whole-sav'/name,sav_out/name)
        for a,b in ((proof_path,'integer-clock-proof.json'),(root/'whole-sav/export-summary.json','export-summary.json'),
            (root/'rtl/summary.json','rtl-summary.json'),(root/'saved-replay/chat-acceptance-summary.json','saved-acceptance.json'),
            (root/'latency.json','latency.json')):copy(a,receipts/b)
        source_manifest={str(p.relative_to(target)):sha(p) for p in sorted(target.rglob('*')) if p.is_file()}
        (receipts/'source-manifest.json').write_text(json.dumps(source_manifest,indent=2)+'\n')
        architecture=read(root/'architecture.json')
        architecture['actual_core_sha256']=sha(base/'chat_lm.v')
        architecture['actual_rom_sha256']=sha(base/'model/weights.v')
        architecture['actual_weights_sha256']=MODEL
        if role=='minimum':
            rom_proof=read(root/'rom-proof/summary.json')
            assert rom_proof['passed'] and rom_proof['all_known_addresses_checked']==2048
            copy(root/'rom-proof/summary.json',receipts/'exact-rom-equivalence.json')
            original=base/'model/original-weights.v'
            original_scalar=repo/'build-embedded/chat-16g-proofs/serial-fused-independent/summary.json'
            assert sha(original) in read(original_scalar)['sources_sha256'].values()
            assert sha(base/'model/weights.v') in rom_proof['sources_sha256'].values()
            composition={'passed':True,'scope':'Same frozen model/core as the independent scalar proof. Exact replacement ROM is independently checked at every known and ternary/X/Z address; new global RTL and actual SAV replay also pass.',
                'same_core_sha256':sha(base/'chat_lm.v'),'same_model_sha256':MODEL,
                'original_rom_sha256':sha(original),'replacement_rom_sha256':sha(base/'model/weights.v'),
                'original_scalar_proof_sha256':sha(original_scalar),'direct_replacement_serial_proof_sha256':sha(proof_path),
                'rom_equivalence_sha256':sha(root/'rom-proof/summary.json'),
                'new_native_receipt_sha256':sha(root/'saved-replay/chat-acceptance-summary.json')}
            (receipts/'composed-equivalence.json').write_text(json.dumps(composition,indent=2)+'\n')
            architecture['rom_factor']=read(base/'model/weights.v.factor.json')
        else:
            pairproof=repo/'results/chat-gpu-training-20261014/distillation-16g-20261014/paired-rom-probe-20261014/proof-low3/summary.json'
            assert read(pairproof)['passed']
            copy(pairproof,receipts/'exact-paired-rom-equivalence.json')
            copy(repo/'build-embedded/chat-16g-proofs/conditional-round2-q4-paired-serial/summary.json',receipts/'intermediate-paired526-integer-proof.json')
        (receipts/'architecture.json').write_text(json.dumps(architecture,indent=2)+'\n')
        variants.append({'name':role,'manual_elements':area['elements'],'automatic_elements':expected_count,
            'input_token_cycles':latency['input_token_cycles'],'output_token_cycles':expected_clocks,
            'manual_sha256':area['sha256'],'automatic_sha256':area['automatic_sha256'],
            'core_sha256':sha(base/'chat_lm.v'),'rom_sha256':sha(base/'model/weights.v'),
            'model_sha256':MODEL,'latency':latency['measured_turns'],'max_reply_core_cycles':latency['max_reply_core_cycles']})
    for name in ('verify_serial_fused.py','verify_hardwired.py','verify_paired_serial.py','verify_serial_q5.py','measure_clock_budget.py'):
        copy(repo/'test/0035.chat_llm/hardwired/verification'/name,out/'tools/verification'/name)
    for name in ('generate_conditional_round2_core.py','generate_factored_weight_rom.py','generate_paired_mac_core.py','generate_paired_weight_rom.py',
        'verify_factored_weight_rom.py','verify_paired_weight_rom.py','bind_model_to_proven_hardware.py','observe_serial_core_clocks.py'):
        copy(repo/'test/0035.chat_llm/hardwired/debug'/name,out/'tools/hardwired/debug'/name)
    copy(repo/'test/0035.chat_llm/hardwired/model_contract.py',out/'tools/hardwired/model_contract.py')
    copy(repo/'test/0035.chat_llm/hardwired/generate_serial_fused_core.py',out/'tools/hardwired/generate_serial_fused_core.py')
    copy(repo/'test/0035.chat_llm/hardwired/debug/round2_release_staging.md',out/'provenance/round2-release-staging-plan.md')
    for name in ('round2-initial-circuit-screen-20261014.json','round2-paired-526-area-native-20261014.json','round2-paired-498-area-native-20261014.json'):
        p=repo/'test/0035.chat_llm/hardwired/debug/receipts'/name
        if p.exists():copy(p,out/'receipts/initial-screen'/name)
    bridge=repo/'build-embedded/chat-validation/clock-bridge.json'
    assert read(bridge)['passed']
    copy(bridge,out/'receipts/automatic-clock-threshold-bridge.json')
    summary={'hardware_passed':True,'release_sealed':False,'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'default':'minimum','compiler_sha256':COMPILER,'quality_preserved_model_sha256':MODEL,
        'variants':variants,'prior_product_manifest_sha256':prior_manifest_sha,
        'training_round2_final_audit_and_model_selection_pending':True,'current_repository_default_promoted':False,
        'automatic_clock_proof_scope':'Unchanged ideal square source/catalog voltage thresholds/real JK load bridge; complete neural SAV replay uses the manual digital clock',
        'final_sha256_manifest_pending':True}
    (out/'release-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (out/'README.md').write_text('''# 第二轮聊天电路审阅暂存

这是审阅暂存目录，最终训练审计、模型选择和文件清单仍待收尾。
默认电路为 8858 个元件、878 时钟/token；alternate-faster/ 为 9401 个元件、498 时钟/token。
这两组电路使用原来相同的有限英语模型，均通过完整 RTL 和实际 SAV 回放。
更快电路通过独立成对乘法、整数前缀、回压、复位、截止和周期检查。
最小电路保持同一已证明核心，其压缩 ROM 通过全部地址和 X/Z 的等价检查。

输入 ASCII 字节，脉冲 char_commit 后释放；Enter 为 10 或 13，空格为 32。
每个字符先等 ready。输出为 8 列×4 行的原生 8 位显示，scroll_up/down 查看历史。
将 rst_n 置 0 等几次时钟，再置 1。

faster 的 hi/hello/bye Enter 到下一轮可输入为 3700/7548/4872 时钟。
20 kHz 下名义仿真时间为 0.185/0.3774/0.2436 秒；这不是模拟器实际运行时间。
source/ 保存两组冻结 Verilog、JSON 和测试源；receipts/ 保存证明和延迟预算。
prior-training-16g/ 和 receipts/prior-training16/ 为上一轮训练记录。
旧产品及其清单未被修改。本目录在最终资料加入后才生成新的 SHA256SUMS。
''')
    assert all(sha(Path(p))==digest for p,digest in protected.items())
    assert sha(old/'SHA256SUMS')==prior_manifest_sha
    assert not (out/'SHA256SUMS').exists()
    print(json.dumps({'bundle':str(out),'manifest_sealed':False,'variants':[{k:v for k,v in row.items() if k!='latency'} for row in variants]},indent=2))


if __name__=='__main__':main()
