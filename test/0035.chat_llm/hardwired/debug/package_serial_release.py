#!/usr/bin/env python3
"""Freeze the two independently verified accepted-weight serial derivatives.

Run on SSH Linux after arithmetic, RTL, actual SAV replay and latency receipts
pass. Copies artifacts without changing the accepted repository or old bundle.
The new 16 GiB student experiment is retained as diagnostic evidence only.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil

COMPILER_SHA = '887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5'
MODEL_SHA = '081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    assert sha(source) == sha(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--minimum', type=Path, required=True)
    parser.add_argument('--faster', type=Path, required=True)
    parser.add_argument('--minimum-proof', type=Path, required=True)
    parser.add_argument('--faster-proof', type=Path, required=True)
    parser.add_argument('--student-run', type=Path, required=True)
    parser.add_argument('--resource-certificate', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    repo, binary, output = args.repo.resolve(), args.binary.resolve(), args.output.resolve()
    if output.exists():
        raise FileExistsError('Do not replace an existing release bundle')
    assert sha(binary) == COMPILER_SHA
    baseline = repo / 'test/0035.chat_llm/model/weights.json'
    assert sha(baseline) == MODEL_SHA
    student = args.student_run.resolve()
    pipeline = read(student / 'pipeline-summary.json')
    assert pipeline['passed'] and pipeline['source_frozen']
    assert pipeline['memory_limit_bytes'] == 16 * 1024 ** 3 and pipeline['memory_swap_max'] == 0
    assert read(student / 'source-before.sha256.json') == read(student / 'source-after.sha256.json')
    training = {seed: read(student / f'student-{seed}/training-report.json') for seed in (2045, 2046)}
    assert all(report['passed'] and report['actual_optimizer_seconds'] >= 1800 for report in training.values())
    output.mkdir(parents=True)
    variants = []
    for name, root, proof_file, clocks, automatic_elements in (
        ('minimum', args.minimum.resolve(), args.minimum_proof.resolve(), 878, 9041),
        ('faster', args.faster.resolve(), args.faster_proof.resolve(), 850, 9252)):
        proof, exported, rtl, saved, latency = (
            read(path) for path in (proof_file, root / 'whole-sav/export-summary.json',
                                   root / 'rtl/summary.json', root / 'saved-replay/chat-acceptance-summary.json',
                                   root / 'latency.json'))
        assert all(report['passed'] for report in (proof, exported, rtl, saved, latency))
        assert proof['output_token_interval_cycles'] == clocks
        assert proof['counts']['rom_checks'] == 2048 and proof['counts']['decoder_cases'] == 1920
        assert proof['counts']['cap_generations'] == 6 and proof['counts']['aborts'] == 44
        assert latency['output_token_cycles'] == clocks
        assert latency['oracle_sha256'] == rtl['oracle_sha256'] == saved['oracle_sha256']
        assert latency['core_proof_sha256'] == sha(proof_file)
        source = root / 'test/0035.chat_llm'
        assert sha(source / 'model/weights.json') == MODEL_SHA
        assert sha(source / 'chat_lm.v') in proof['sources_sha256'].values()
        record = exported['exports'][0]
        assert record['automatic']['elements'] == automatic_elements
        assert record['elements'] <= 10000 and automatic_elements <= 10000
        assert saved['saved_hardware'][0]['save_sha256'] == record['sha256']
        for path in sorted(source.rglob('*')):
            if path.is_file():
                copy(path, output / 'source' / name / 'test/0035.chat_llm' / path.relative_to(source))
        sav_dir = output if name == 'minimum' else output / 'alternate-faster'
        for filename in ('chat-byte-O4.sav', 'chat-byte-O4-automatic.sav'):
            copy(root / 'whole-sav' / filename, sav_dir / filename)
        receipt_dir = output / 'receipts' / name
        for source_file, filename in (
            (proof_file, 'integer-clock-proof.json'),
            (root / 'whole-sav/export-summary.json', 'export-summary.json'),
            (root / 'rtl/summary.json', 'rtl-summary.json'),
            (root / 'saved-replay/chat-acceptance-summary.json', 'saved-acceptance.json'),
            (root / 'latency.json', 'latency.json'),
            (root / 'architecture.json', 'architecture.json'),
            (root / 'source-manifest.json', 'source-manifest.json')):
            copy(source_file, receipt_dir / filename)
        variants.append({'name': name, 'manual_elements': record['elements'],
                         'automatic_elements': automatic_elements, 'output_token_cycles': clocks,
                         'manual_sha256': record['sha256'], 'automatic_sha256': record['automatic_sha256'],
                         'core_sha256': sha(source / 'chat_lm.v'), 'latency': latency['measured_turns']})
    copy(binary, output / 'bin/linux-x86_64/verilog2plsav')
    copy(repo / 'build-embedded/saved_chat_sim', output / 'bin/linux-x86_64/saved_chat_sim')
    copy(repo / 'build-embedded/libphyengine.so', output / 'bin/linux-x86_64/libphyengine.so')
    copy(repo / 'build-embedded/chat_clock_bridge', output / 'bin/linux-x86_64/chat_clock_bridge')
    for filename in ('export_chat.py', 'validate_chat.py', 'byte_terminal_reference.py'):
        copy(repo / 'test/0035.chat_llm' / filename, output / 'tools' / filename)
    for filename in ('verify_serial_fused.py', 'verify_hardwired.py', 'measure_clock_budget.py'):
        copy(repo / 'test/0035.chat_llm/hardwired/verification' / filename,
             output / 'tools/verification' / filename)
    copy(repo / 'test/0035.chat_llm/hardwired/generate_serial_fused_core.py',
         output / 'tools/generate_serial_fused_core.py')
    copy(repo / 'test/0035.chat_llm/hardwired/archives/accepted-20261013/chat_lm.v',
         output / 'source/accepted-20261013/chat_lm.v')
    copy(repo / 'third-parties/yosys/COPYING', output / 'licenses/Yosys-COPYING')
    for filename in ('pipeline-summary.json', 'source-before.sha256.json', 'source-after.sha256.json',
                     'training-cgroup-start.json', 'training-cgroup-final.json', 'validation-selection.json',
                     'forward-proof-cpu.json', 'forward-proof-v100.json', 'exit-status.json', 'gpu-telemetry.csv',
                     'final-evaluation/heldout-report.json'):
        copy(student / filename, output / 'training-16g' / filename)
    for seed in (2045, 2046):
        for filename in ('training-report.json', 'started.json', 'weights.json'):
            copy(student / f'student-{seed}' / filename, output / 'training-16g' / f'student-{seed}' / filename)
    created = repo / 'results/chat-gpu-training-20261014/distillation-16g-20261014/cgroup-created.json'
    copy(created, output / 'training-16g/cgroup-created.json')
    if args.resource_certificate:
        copy(args.resource_certificate.resolve(), output / 'training-16g/resource-certificate.json')
    audit = repo / 'test/0035.chat_llm/hardwired/distillation/receipts/20261014-16g'
    for path in sorted(audit.rglob('*')):
        if path.is_file():
            copy(path, output / 'receipts/training16' / path.relative_to(audit))
    workflow = output / 'workflow/test/0035.chat_llm'
    scripts = repo / 'test/0035.chat_llm/hardwired/distillation'
    for path in sorted(scripts.glob('*.py')):
        copy(path, workflow / 'hardwired/distillation' / path.name)
    copy(scripts / 'teacher-launch.json', workflow / 'hardwired/distillation/teacher-launch.json')
    for filename in ('train_model.py', 'train_model_torch.py', 'finetune_context_torch.py',
                     'model/weights.json', 'model/corpus.tsv', 'model/training_corpus.tsv',
                     'hardwired/model_contract.py', 'hardwired/verification/prove_student_forward.py',
                     'hardwired/verification/verify_hardwired.py'):
        copy(repo / 'test/0035.chat_llm' / filename, workflow / filename)
    for path in sorted((repo / 'test/0035.chat_llm/hardwired/training').glob('*.py')):
        copy(path, workflow / 'hardwired/training' / path.name)
    for filename in ('fair-integer-comparison-summary.json', 'exact-integer-evaluation-summary.json',
                     'requested_30min_training_report.json'):
        candidate = repo / 'test/0035.chat_llm/model/provenance' / filename
        if candidate.is_file():
            copy(candidate, output / 'accepted-model-training' / filename)
    copy(repo / 'test/embedded_yosys/receipts/async-string-regression-20261014.json',
         output / 'receipts/compiler-async-regression.json')
    certificate = {
        'passed': True, 'created_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'default': 'minimum', 'quality_preserved_model_sha256': MODEL_SHA,
        'archived_original_core_sha256': sha(output / 'source/accepted-20261013/chat_lm.v'),
        'compiler_sha256': COMPILER_SHA, 'converter_has_embedded_yosys_and_abc': True,
        'runtime_library_sha256': sha(repo / 'build-embedded/libphyengine.so'),
        'manual_saved_replay_runner_sha256': sha(repo / 'build-embedded/saved_chat_sim'),
        'variants': variants, 'current_training_memory_limit_bytes': 16 * 1024 ** 3,
        'current_training_memory_swap_max': 0,
        'current_student_actual_optimizer_seconds': {str(seed): report['actual_optimizer_seconds']
                                                     for seed, report in training.items()},
        'current_students_promoted': False,
        'current_students_role': 'Completed 30-minute diagnostics; frozen validation winner failed product eligibility and accuracy decreased. Accepted weights preserved.',
        'automatic_clock_proof_scope': 'Same accepted native source/threshold bridge; complete neural equivalence replay uses the manual digital-clock SAV.'}
    (output / 'release-summary.json').write_text(json.dumps(certificate, indent=2) + '\n')
    readme = '''# 16 GiB 训练与优化后的 8 位聊天电路

默认加载 `chat-byte-O4-automatic.sav`：完整电路 **9041 个元件**，每输出 token **878 个时钟**。
手动验证版 `chat-byte-O4.sav` 共 **9039 个元件**。原版为 9051 / 9049 个元件和 906 个时钟。
`alternate-faster/` 提供 **9252 个元件、850 个时钟/token** 的速度优先版本。
两者使用原来已验证的同一模型，字符结果与原模型相同；该有限英语演示模型没有通用知识能力。

将 `rst_n` 置 0 等几次时钟，再置 1。把 `char_in[7:0]` 的十进制值设为一个字符的 ASCII，
升起 `char_commit` 后释放，下一字符先等待 `ready`。输入 104、105、10 提交 `hi`；空格为 32，
Enter 为 10 或 13。32 个原生 8 位显示器按 8 列 × 4 行排列，显示 ASCII 字节数值。
使用 `scroll_up` / `scroll_down` 查看最多 8 行历史，按一次后释放。

默认版 Enter 到下一轮可输入：`hi` 6492、`hello` 13256、`bye` 8552 时钟。
20 kHz 下名义仿真时间分别为 0.3246、0.6628、0.4276 秒；实际模拟器运行时间另取决于机器和软件。
两个版本均通过独立整数/ROM/时钟/回压/复位/64-token 截止检查和实际完整 SAV 回放。

本次离线教师和两张 V100 的两个学生实验全部在共享 **16 GiB、swap=0** cgroup 中完成。
每个学生均完成至少 1800 秒实际优化器训练。新学生的准确率下降且未满足发布要求，保留在
`training-16g/` 作为实验记录，未替换上述已验证模型；当前发布只优化该模型的电路。
CPU 综合与物理回放使用单独的 64 GiB、swap=0 测试 cgroup。

`bin/linux-x86_64/verilog2plsav` 已链接 Yosys 和 ABC，转换不需要外部 yosys/abc 或模型服务。
Linux 上可从冻结源文件重新导出并排列完整电路：

```sh
python3 tools/export_chat.py --binary bin/linux-x86_64/verilog2plsav \\
  --repo source/minimum --output regenerated --levels 4 --limit 10000
```

`source/minimum/` 与 `source/faster/` 保存各自的完整 Verilog、权重和测试源；
`receipts/` 保存数学、RTL、实际 SAV、时钟延迟与异步复位证明。
`release-summary.json` 记录组件数量、编译器与模型摘要；`SHA256SUMS` 校验全部交付文件。
'''
    (output / 'README.md').write_text(readme)
    manifest = {str(path.relative_to(output)): sha(path)
                for path in sorted(output.rglob('*')) if path.is_file()}
    (output / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in manifest.items()))
    assert all(sha(output / name) == value for name, value in manifest.items())
    assert sha(baseline) == MODEL_SHA and sha(binary) == COMPILER_SHA
    print(json.dumps({'bundle': str(output), 'files': len(manifest) + 1, 'variants': variants,
                      'current_student_actual_optimizer_seconds': certificate['current_student_actual_optimizer_seconds']}, indent=2))


if __name__ == '__main__':
    main()
