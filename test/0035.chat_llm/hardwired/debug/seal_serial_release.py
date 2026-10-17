#!/usr/bin/env python3
"""Append the final resource audit and rejected-student proof, then hash all files."""
import argparse
import json
from pathlib import Path
from package_serial_release import copy, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--experimental-proof', type=Path, required=True)
    args = parser.parse_args()
    repo, bundle, proof_file = args.repo.resolve(), args.bundle.resolve(), args.experimental_proof.resolve()
    proof = json.loads(proof_file.read_text())
    assert proof['passed']
    audit = repo / 'test/0035.chat_llm/hardwired/distillation/receipts/20261014-16g'
    for path in sorted(audit.rglob('*')):
        if path.is_file():
            copy(path, bundle / 'receipts/training16' / path.relative_to(audit))
    copy(proof_file, bundle / 'receipts/experimental-not-promoted/student2046-integer-rtl-proof.json')
    heldout = json.loads((bundle / 'training-16g/final-evaluation/heldout-report.json').read_text())
    baseline = next(item for item in heldout['reports'] if item['kind'] == 'accepted_baseline')
    selected = next(item for item in heldout['reports'] if item['seed'] == heldout['selected_seed'])
    scope = json.loads((bundle / 'receipts/experimental-not-promoted/SCOPE.json').read_text())
    scope.update(student_next_token_accuracy=selected['independent_test']['next_token_accuracy'],
                 baseline_next_token_accuracy=baseline['independent_test']['next_token_accuracy'],
                 quality_eligible=heldout['quality_eligible_for_further_hardware_acceptance'],
                 full_physical_sav_replay_performed=False, promoted=False)
    assert scope['quality_eligible'] is False
    (bundle / 'receipts/experimental-not-promoted/SCOPE.json').write_text(json.dumps(scope, indent=2) + '\n')
    summary = json.loads((bundle / 'release-summary.json').read_text())
    summary['resource_certificate'] = 'receipts/training16/resource-certificate.json'
    summary['resource_certificate_sha256'] = sha(bundle / summary['resource_certificate'])
    summary['experimental_not_promoted'] = scope
    (bundle / 'release-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    readme = (bundle / 'README.md').read_text()
    readme = readme.replace('仅保留  的实测与范围声明，未进行完整物理 SAV 回放。',
                            '仅保留 receipts/experimental-not-promoted/ 的实测与范围声明，未进行完整物理 SAV 回放。')
    if '9234 元件、202 时钟/token' not in readme:
        marker = 'CPU 综合与物理回放使用单独的 64 GiB、swap=0 测试 cgroup。'
        extra = ('新学生的双通道完整电路为 9234 元件、202 时钟/token，整数/RTL 检查通过；因质量下降，\n'
                 '仅保留 receipts/experimental-not-promoted/ 的实测与范围声明，未进行完整物理 SAV 回放。\n')
        assert readme.count(marker) == 1
        readme = readme.replace(marker, extra + marker)
    (bundle / 'README.md').write_text(readme)
    manifest = {str(path.relative_to(bundle)): sha(path)
                for path in sorted(bundle.rglob('*')) if path.is_file() and path.name != 'SHA256SUMS'}
    (bundle / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in manifest.items()))
    assert all(sha(bundle / name) == value for name, value in manifest.items())
    print(json.dumps({'bundle': str(bundle), 'files': len(manifest) + 1,
                      'manifest_sha256': sha(bundle / 'SHA256SUMS'),
                      'resource_certificate_sha256': summary['resource_certificate_sha256'],
                      'experimental_proof_sha256': sha(proof_file)}, indent=2))


if __name__ == '__main__':
    main()
