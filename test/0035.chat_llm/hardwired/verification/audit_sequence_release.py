#!/usr/bin/env python3
"""Independently inspect the immutable round3 bundle; no circuit or model execution."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys


EXPECTED = {
    'manifest': '3a2b661ce0255d0216b02febc91b2e1aed457400671d2e379e9ac3e755785a02',
    'compiler': '887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5',
    'physical': '081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc',
    'logical': 'c3102ca84a7da288715c51740d1971e5e0dc629b8a4087acd2b53acf1e41ada4',
    'core': '35f3a5739fe5c1bbc78d259761a0fee6b6a6935cc5e80b36d38a979f18506515',
    'rom': '39acf81231d2d76d676365716f3db3d7015fc41e5d83160b6aa6bfd853e5d519',
    'auto': '5ea1f2a9fa41434d84757e1b4fcd40d0079c74e8cce3849ff5eba679ffbc7a80',
    'manual': 'cdced5431a3bc0c3e7406cd8fd0cfb7f93120663cb309b03038242251b4dd830',
    'area': 'af061876c174a5f1219eac1e8dc280d6d6f82db4ef262ab893c5cb02a7681141',
    'hardware': '41f644ec3e47c803d33557c966da25663737869712c3b62364b035d4ab025035',
    'native': 'ef5644369a65ff930e206a764b8654a66ba17968bd2972f0b45cd68c2b367f07',
    'packager': 'fdf6604dbe4ad03702e1791657a9c68f9feb036818478f7b80fb949937199558',
    'rescale_source': 'b911c422ea9c9f81e03d5ec70526afc117bafb49e25d0463bb6814f488aad1cd',
}
HOST_REPO = Path('/home/macromodel/Documents/phy-engine-plsav-20261013-fixed')
PARENT = Path('/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/phyengine.slice/phyengine-chat.slice/phyengine-chat-training16.slice/phyengine-chat-training16-20261014.slice')


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def read(path):
    return json.loads(path.read_text())


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def status(path):
    result = read(path)['Experiment']['StatusSave']
    return json.loads(result) if isinstance(result, str) else result


def flatten(value):
    if isinstance(value, list):
        return [number for item in value for number in flatten(item)]
    assert type(value) is int
    return [value]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert sys.platform == 'linux'
    bundle, output = args.bundle.resolve(), args.output.resolve()
    assert not output.exists() and not output.is_relative_to(bundle)
    cgroup = Path('/proc/self/cgroup').read_text().strip()
    member = next(line.split(':', 2)[2] for line in cgroup.splitlines() if line.startswith('0::'))
    leaf = Path('/sys/fs/cgroup') / member.lstrip('/')
    assert leaf.is_relative_to(PARENT)
    resource = {}
    for kind, directory in (('leaf', leaf), ('shared_parent', PARENT)):
        state = {n: (directory / n).read_text().strip() for n in
                 ('memory.max', 'memory.swap.max', 'memory.swap.current', 'memory.events')}
        assert state['memory.max'] == '17179869184' and state['memory.swap.max'] == '0'
        assert state['memory.swap.current'] == '0'
        resource[kind] = dict(path=str(directory), **state)
    manifest = bundle / 'SHA256SUMS'
    assert sha(manifest) == EXPECTED['manifest']
    entries = {}
    for line in manifest.read_text().splitlines():
        match = re.fullmatch(r'([a-f0-9]{64})  (.+)', line)
        assert match, line
        digest, name = match.groups()
        path = PurePosixPath(name)
        assert not path.is_absolute() and '..' not in path.parts and name not in entries
        entries[name] = digest
    actual = {str(path.relative_to(bundle)): path for path in bundle.rglob('*') if path.is_file()}
    assert len(entries) == 526 and len(actual) == 527
    assert set(actual) == set(entries) | {'SHA256SUMS'}
    assert not any(path.is_symlink() for path in bundle.rglob('*'))
    assert sum(path.stat().st_size for path in actual.values()) == 103313260
    for name, digest in entries.items():
        assert sha(actual[name]) == digest, name
    source = bundle / 'source/faster-cached/test/0035.chat_llm'
    fixed = {'compiler': bundle / 'bin/linux-x86_64/verilog2plsav', 'core': source / 'chat_lm.v',
             'rom': source / 'model/weights.v', 'physical': source / 'model/weights.json',
             'logical': bundle / 'source/faster-cached/logical-model/weights.json',
             'manual': bundle / 'chat-byte-O4.sav', 'auto': bundle / 'chat-byte-O4-automatic.sav',
             'area': bundle / 'receipts/faster-cached/final-area-manifest.json',
             'hardware': bundle / 'receipts/faster-cached/physical-hardware-manifest.json',
             'native': bundle / 'receipts/faster-cached/saved-acceptance.json',
             'packager': bundle / 'tools/hardwired/debug/package_sequence_release.py',
             'rescale_source': bundle / 'tools/hardwired/debug/prove_exact_model_rescale.py'}
    assert all(sha(path) == EXPECTED[name] for name, path in fixed.items())
    assert fixed['compiler'].read_bytes()[:4] == b'\x7fELF'
    physical, logical = read(fixed['physical']), read(fixed['logical'])
    counts = {}
    for name in ('wx', 'wh', 'bh', 'wo', 'bo', 'wp', 'wc'):
        p, l = flatten(physical[name]), flatten(logical[name])
        assert l == [2 * value for value in p]
        counts[name] = len(p)
    assert sum(counts.values()) == 1614
    manual, auto = status(fixed['manual']), status(fixed['auto'])
    me = {element['Identifier']: element for element in manual['Elements']}
    ae = {element['Identifier']: element for element in auto['Elements']}
    assert len(me) == len(manual['Elements']) == 9865 and len(ae) == len(auto['Elements']) == 9867
    clocks = [e for e in me.values() if e['ModelID'] == 'Logic Input' and e.get('Label') == 'clk']
    assert len(clocks) == 1
    clock_id = clocks[0]['Identifier']
    assert set(me) - set(ae) == {clock_id}
    extra = [ae[key] for key in set(ae) - set(me)]
    assert Counter(e['ModelID'] for e in extra) == Counter(['Square Source', 'Ground Component', 'Yes Gate'])
    assert all(me[key] == ae[key] for key in set(me) & set(ae))
    square, ground, bridge = [next(e for e in extra if e['ModelID'] == model)
                             for model in ('Square Source', 'Ground Component', 'Yes Gate')]
    transformed = []
    for wire in manual['Wires']:
        wire = dict(wire)
        for end in ('Source', 'Target'):
            if wire[end] == clock_id:
                assert wire[end + 'Pin'] == 0
                wire[end], wire[end + 'Pin'] = bridge['Identifier'], 1
        transformed.append(wire)
    for a, ap, b, bp in ((square['Identifier'], 0, bridge['Identifier'], 0),
                         (square['Identifier'], 1, ground['Identifier'], 0)):
        transformed.append({'Source': a, 'SourcePin': ap, 'Target': b, 'TargetPin': bp, 'ColorName': '蓝色导线'})
    assert Counter(map(canonical, transformed)) == Counter(map(canonical, auto['Wires']))
    receipt = bundle / 'receipts/faster-cached'
    native, rtl = read(fixed['native']), read(receipt / 'rtl-summary.json')
    assert native['passed'] and rtl['passed'] and native['independent_rtl_summary'] == rtl
    assert native['independent_rtl_summary_sha256'] == sha(receipt / 'rtl-summary.json')
    replay = next(r for r in native['saved_hardware'] if r['save_sha256'] == EXPECTED['manual'])
    assert replay['passed'] and replay['complete_sav_elements'] == 9865 and replay['compared_phases'] == 36525
    assert replay['physical_display_bit_checks'] == 2304 and replay['defined_control_bit_checks'] > 0
    for role, suffix in (('physical', '/model/weights.json'), ('core', '/chat_lm.v'), ('rom', '/model/weights.v')):
        assert [digest for name, digest in rtl['sources_sha256'].items() if name.endswith(suffix)] == [EXPECTED[role]]
    automatic = read(receipt / 'automatic-binding.json')
    assert automatic['passed'] and automatic['manual_sha256'] == EXPECTED['manual'] and automatic['automatic_sha256'] == EXPECTED['auto']
    assert automatic['native_acceptance_sha256'] == EXPECTED['native']
    assert automatic['fresh_native_clock_bridge_sha256'] == sha(receipt / 'native-clock-bridge.json')
    assert 'not a complete analog transient replay' in automatic['proof_scope']
    assert read(receipt / 'native-clock-bridge.json')['passed']
    digest_index = set(entries.values())
    for role, artifact in read(fixed['hardware'])['artifacts'].items():
        assert artifact['sha256'] in digest_index, ('unpackaged proof dependency', role)
    proof_program_sources = 0
    current_proofs = [bundle / 'receipts/restart16' / device / filename
                      for device in ('proof-cpu', 'proof-v100')
                      for filename in ('forward-proof.json', 'training-proof.json')]
    current_proofs += [bundle / 'receipts/restart16/cache-independent/partial8' / name
                       for name in ('algebra.json', 'clocks/summary.json')]
    current_proofs += [bundle / 'receipts/restart16/cache-independent/full-expanded-low2-rom/summary.json']
    for path in current_proofs:
        proof = read(path)
        assert proof['passed']
        for name, digest in proof.get('sources_sha256', {}).items():
            if not name.endswith('.py'):
                continue
            matches = [rel for rel, value in entries.items() if Path(rel).name == Path(name).name and value == digest]
            assert matches, ('executed proof source missing/changed', name, digest)
            proof_program_sources += 1
        if 'device' in proof:
            assert proof['device'] == ('cpu' if 'proof-cpu' in path.parts else 'cuda:0')
            assert proof['memory_max'] == 17179869184 and proof['memory_swap_max'] == 0
            assert proof['torch_version'] == '2.10.0+cu128' and proof['cuda_version'] == '12.8'
    training_root = bundle / 'training-sequence-round3'
    worker_times = {}
    for seed in (2049, 2050):
        worker = training_root / f'training/student-{seed}'
        trained = read(worker / 'training-report.json')
        assert trained['passed'] and 1800 <= trained['actual_optimizer_seconds'] < 1801
        assert trained['selected_checkpoint_optimizer_seconds'] == trained['selected_checkpoint_step'] == 0
        assert sha(worker / 'weights.json') == EXPECTED['logical']
        worker_times[str(seed)] = trained['actual_optimizer_seconds']
        path = bundle / f'receipts/restart16/model-equivalence/seed{seed}-partial8-low2.json'
        rescale = read(path)
        assert rescale['passed'] and rescale['physical_model_sha256'] == EXPECTED['physical'] and rescale['logical_model_sha256'] == EXPECTED['logical']
        assert rescale['arithmetic']['total_coefficients'] == 1614 and rescale['whole_sav_components'] == 9865
        assert all(EXPECTED[k] in rescale['sources_sha256'].values() for k in ('physical', 'logical', 'core', 'rom', 'manual', 'native', 'rescale_source'))
        auto_rescale = read(bundle / f'receipts/cache-screen/seed{seed}-automatic-equivalence.json')
        assert auto_rescale['passed'] and auto_rescale['arithmetic_rescale_sha256'] == sha(path)
        assert auto_rescale['automatic_binding_sha256'] == sha(receipt / 'automatic-binding.json')
        assert auto_rescale['automatic_sav_sha256'] == EXPECTED['auto'] and auto_rescale['manual_sav_sha256'] == EXPECTED['manual']
    for stage in ('training', 'evaluation'):
        folder = training_root / stage
        assert read(folder / 'pipeline-summary.json')['passed']
        source_map = read(folder / 'source-before.sha256.json')
        assert source_map == read(folder / 'source-after.sha256.json')
        for name, digest in source_map.items():
            assert sha(bundle / 'workflow' / name) == sha(HOST_REPO / name) == digest, name
        cg = read(folder / 'cgroup-final.json')
        for state in (cg, cg['shared_parent']):
            assert state['memory_max'] == 17179869184 and state['memory_swap_max'] == 0
            events = dict(line.split() for line in state['memory_events'].splitlines())
            assert events['oom'] == events['oom_kill'] == '0'
    inner_manifests = 0
    for path in bundle.rglob('SHA256-MANIFEST.json'):
        for name, entry in read(path).items():
            file = path.parent / name
            assert sha(file) == entry['sha256'] and file.stat().st_size == entry['bytes']
        inner_manifests += 1
    sealed = training_root / 'sealed-training-evidence'
    sealed_eval = training_root / 'sealed-evaluation-evidence'
    # Match current live evidence by its declared purpose, rather than treating
    # historical failed-launch diagnostics as successful current evidence.
    sealed_correspondences = 0
    historical_sealed_files = []
    sealed_only_live_receipts = []
    historical_document_updates = []
    for folder in (sealed, sealed_eval):
        for name in read(folder / 'SHA256-MANIFEST.json'):
            path = folder / name
            counterpart = None
            if name.startswith(('training/', 'evaluation/')):
                counterpart = training_root / name
                if name == 'training/gpu-telemetry.csv' and not counterpart.exists():
                    counterpart = HOST_REPO / 'results/chat-gpu-training-20261014/distillation-16g-20261014/sequence-round3-run-002/gpu-telemetry.csv'
                    sealed_only_live_receipts.append({'sealed': str(path.relative_to(bundle)),
                                                      'live_original': str(counterpart)})
            elif name.startswith('workflow/'):
                counterpart = bundle / name
            elif name.startswith('proofs/'):
                counterpart = bundle / 'receipts/restart16' / name.removeprefix('proofs/')
            elif name.startswith('hardware-gate/equivalence/'):
                filename = Path(name).name
                counterpart = (bundle / 'receipts/cache-screen' / filename if 'automatic' in filename else
                               bundle / 'receipts/restart16/model-equivalence' / filename)
            elif name == 'hardware-gate/final-area-manifest.json':
                counterpart = receipt / 'final-area-manifest.json'
            if counterpart is None:
                historical_sealed_files.append(str(path.relative_to(bundle)))
                continue
            if name == 'workflow/test/0035.chat_llm/hardwired/conditional_round3/README.md':
                assert sha(path) == 'b7b251ce9ccc55713c618bcbcb718d2b47baa7d0816320617fbcb690623ea929'
                assert sha(counterpart) == '8d3a4899cca952434206748c9faffe08d27d3b6acacca91da5ceeff7d356e0a0'
                assert 'test/0035.chat_llm/hardwired/conditional_round3/README.md' not in read(training_root / 'training/source-before.sha256.json')
                historical_document_updates.append({'historical_startup_snapshot': str(path.relative_to(bundle)),
                    'historical_sha256': sha(path), 'final_result_document': str(counterpart.relative_to(bundle)),
                    'final_sha256': sha(counterpart), 'classification': 'Startup-before-training README retained as historical evidence; current README adds final results. It is not a frozen execution dependency; runtime source/data are byte-identical.'})
                continue
            assert counterpart.is_file() and sha(counterpart) == sha(path), ('sealed/live drift', name)
            sealed_correspondences += 1
    evaluation = training_root / 'evaluation'
    selection, held = read(evaluation / 'validation-selection.json'), read(evaluation / 'final-evaluation/heldout-report.json')
    assert selection['selected_seed'] == held['selected_seed'] == 2049 and selection['actual_area_manifest_sha256'] == EXPECTED['area']
    assert held['passed'] and held['choice_frozen_before_any_heldout_evaluation'] and not held['selected_has_measured_original_test_improvement']
    candidate = next(r for r in held['reports'] if r['kind'] == 'candidate' and r['seed'] == 2049)
    assert candidate['weights_sha256'] == EXPECTED['logical']
    test = candidate['independent_test']
    assert (test['exact_complete_replies'], test['examples'], test['next_token_correct'], test['next_token_total']) == (18, 234, 1957, 3514)
    assert candidate['legacy_holdout']['exact_complete_replies'] == 3 and candidate['teacher_holdout']['exact_complete_replies'] == 0
    summary = read(bundle / 'release-summary.json')
    assert summary['passed'] and summary['release_sealed'] and summary['automatic_elements'] == 9867 and summary['manual_elements'] == 9865
    assert summary['model_math_unchanged'] and not summary['model_quality_improved']
    assert summary['training_workers_actual_optimizer_seconds'] == worker_times
    assert summary['packaging_source_sha256'] == EXPECTED['packager']
    assert summary['steady_and_warm_output_token_cycles'] == 426 and summary['cold_first_output_cycles'] == 498
    assert summary['max_core_clocks_including_eos'] == 27337
    assert sha(HOST_REPO / 'test/0035.chat_llm/model/weights.json') == EXPECTED['physical']
    assert sha(HOST_REPO / 'test/0035.chat_llm/chat_lm.v') == '654cdca72e4674e84ad9335d7ac9444a813110565b0f51a7a8ea4f0c87e40e9f'
    assert sha(HOST_REPO / 'test/0035.chat_llm/model/weights.v') == 'af6b657487ba36c4a7a1047088dbb575bc7e2951a0296a8c3aa3ba9e6470424f'
    assert sha(manifest) == EXPECTED['manifest'] and all(sha(actual[name]) == digest for name, digest in entries.items())
    report = {'passed': True, 'scope': 'Independent complete package hashes, literal model correspondence, source/proof/native/clock/artifact and frozen evidence metadata audit only; no new functional test or evaluation',
              'bundle': str(bundle), 'manifest_sha256': EXPECTED['manifest'], 'content_files': 526, 'total_files': 527,
              'total_bytes': 103313260, 'actual_automatic_sav_components': 9867, 'actual_manual_sav_components': 9865,
              'all_original_elements_and_wires_independently_compared': True, 'model_tensor_counts': counts,
              'native_manual_phases': 36525, 'automatic_full_analog_replay_claim': False,
              'training_workers_actual_optimizer_seconds': worker_times, 'inner_manifests_checked': inner_manifests,
              'sealed_evidence_correspondences': sealed_correspondences, 'repository_default_preserved': True,
              'historical_only_sealed_files': historical_sealed_files,
              'sealed_only_live_receipts': sealed_only_live_receipts,
              'historical_document_updates': historical_document_updates,
              'executed_proof_program_source_bindings_checked': proof_program_sources,
              'model_quality_improved': False, 'optimizer_steps': 0, 'gpu_work': False,
              'resource': resource, 'cgroup': cgroup, 'audit_source_sha256': sha(Path(__file__).resolve()),
              'fixed_artifacts_sha256': {name: sha(path) for name, path in fixed.items()}}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(dict(report, receipt=str(output), receipt_sha256=sha(output)), indent=2))


if __name__ == '__main__':
    main()
