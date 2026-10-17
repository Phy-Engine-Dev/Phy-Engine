#!/usr/bin/env python3
"""Bind an exact doubled Q5 logical model to proven Q4 physical circuitry.

This accepts no changed or odd coefficient. It proves model arithmetic over
every signed raw integer and all conservative reachable prefix intervals,
and verifies the supplied physical circuit's existing RTL/native seals.
It performs no training, synthesis, held-out evaluation or native replay.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time


TENSORS = {'wx': (30, 16), 'wh': (16, 16), 'bh': (16,), 'wo': (16, 30),
           'bo': (30,), 'wp': (6, 16), 'wc': (16, 16)}
DECODER = 'conditional_previous_character_and_reply_position'
ALPHABET = 'abcdefghijklmnopqrstuvwxyz '
LEGAL = list(range(27)) + [28]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def tensor_values(value, shape, label):
    if not shape:
        require(type(value) is int, label + ' must contain integers, not booleans/floats')
        return [value]
    require(type(value) is list and len(value) == shape[0], label + ' has the wrong shape')
    result = []
    for index, item in enumerate(value):
        result.extend(tensor_values(item, shape[1:], f'{label}[{index}]'))
    return result


def validate_model(model, bits, fraction):
    expected = {'hidden': 16, 'weight_bits': bits, 'weight_fraction_bits': fraction,
                'weight_scale': 1 << fraction, 'hidden_scale': 64, 'decoder': DECODER,
                'position_bits': 6, 'independent_context_projection': True}
    for field, value in expected.items():
        require(field in model and type(model[field]) is type(value) and model[field] == value,
                'Unsupported model semantics: ' + field)
    for field in ('learned_weight_bits', 'effective_weight_bits'):
        require(field not in model or type(model[field]) is int and model[field] == bits,
                'Unsupported precision metadata: ' + field)
    require(model.get('fixed_residual_diagonal', 0) == 0,
            'Fixed residual variants are outside this exact conditional contract')
    for field in ('vocab', 'vocab_size', 'vocabulary_size'):
        require(field not in model or type(model[field]) is int and model[field] == 30,
                'Different vocabulary: ' + field)
    for field in ('max_reply', 'max_reply_tokens', 'maximum_reply_tokens', 'reply_cap'):
        require(field not in model or type(model[field]) is int and model[field] == 64,
                'Different EOS deadline: ' + field)
    for field in ('max_visible_tokens', 'maximum_visible_tokens'):
        require(field not in model or type(model[field]) is int and model[field] == 63,
                'Different visible character deadline: ' + field)
    require('legal_reply_token_ids' not in model or model['legal_reply_token_ids'] == LEGAL,
            'Different legal reply tokens')
    require('alphabet' not in model or model['alphabet'] == ALPHABET, 'Different character alphabet')
    require('tokens' not in model or model['tokens'] == {'separator': 27, 'eos': 28, 'bos': 29},
            'Different special token identities')
    flattened = {name: tensor_values(model[name], shape, name) for name, shape in TENSORS.items()}
    for name, values in flattened.items():
        require(all(-(1 << (bits - 1)) <= value < 1 << (bits - 1) for value in values),
                name + ' exceeds signed coefficient precision')
    require(sum(map(len, flattened.values())) == 1614, 'Incomplete seven-tensor model')
    return flattened


def prove_models(physical, logical):
    p = validate_model(physical, 5, 4)
    l = validate_model(logical, 6, 5)
    for name in TENSORS:
        require(l[name] == [2 * value for value in p[name]],
                'Logical tensor must be exact physical x2: ' + name)
        require(all(value % 2 == 0 for value in l[name]), 'Odd logical coefficient: ' + name)
    prefix_checks = 0
    ranges = {'encoder': [0, 0], 'decoder': [0, 0], 'scores': [0, 0]}

    def check_prefix(low, high, kind, rounded=False):
        nonlocal prefix_checks
        require(-32768 <= low <= high <= 32767, 'Physical signed raw prefix overflow')
        require(-65536 <= 2 * low <= 2 * high <= 65535, 'Logical signed raw prefix overflow')
        if rounded:
            require(high + 8 <= 32767 and 2 * high + 16 <= 65535, 'Rounding addition overflow')
        ranges[kind][0] = min(ranges[kind][0], low)
        ranges[kind][1] = max(ranges[kind][1], high)
        prefix_checks += 1

    def contribution(matrix, source, destination):
        coefficient = physical[matrix][source][destination]
        return min(-64 * coefficient, 63 * coefficient), max(-64 * coefficient, 63 * coefficient)

    for token in range(30):
        for dest in range(16):
            low = high = 64 * physical['wx'][token][dest]
            check_prefix(low, high, 'encoder')
            low += 64 * physical['bh'][dest]; high += 64 * physical['bh'][dest]
            check_prefix(low, high, 'encoder')
            for source in range(16):
                a, b = contribution('wh', source, dest)
                low += a; high += b
                check_prefix(low, high, 'encoder')
            check_prefix(low, high, 'encoder', True)
            for position in range(64):
                low = high = 64 * physical['wx'][token][dest]
                check_prefix(low, high, 'decoder')
                low += 64 * physical['bh'][dest]; high += 64 * physical['bh'][dest]
                check_prefix(low, high, 'decoder')
                for bit in range(6):
                    if position >> bit & 1:
                        offset = 64 * physical['wp'][bit][dest]
                        low += offset; high += offset
                    check_prefix(low, high, 'decoder')
                for source in range(16):
                    a, b = contribution('wc', source, dest)
                    low += a; high += b
                    check_prefix(low, high, 'decoder')
                check_prefix(low, high, 'decoder', True)
    score_ranges = []
    for token in range(30):
        low = high = 64 * physical['bo'][token]
        check_prefix(low, high, 'scores')
        for source in range(16):
            a, b = contribution('wo', source, token)
            low += a; high += b
            check_prefix(low, high, 'scores')
        score_ranges.append({'token': token, 'physical_minimum': low, 'physical_maximum': high,
                             'logical_minimum': 2 * low, 'logical_maximum': 2 * high})
    negative_ties = positive_ties = clipping_checks = 0
    for raw in range(-32768, 32768):
        physical_q6 = (raw + 8) // 16
        logical_q6 = (2 * raw + 16) // 32
        require(physical_q6 == logical_q6, 'Signed floor rescaling changed rounding')
        require(max(-64, min(63, physical_q6)) == max(-64, min(63, logical_q6)),
                'Signed Q6 clipping changed')
        clipping_checks += 1
        if raw % 16 == 8:
            negative_ties += raw < 0
            positive_ties += raw >= 0
    require(negative_ties > 0 and positive_ties > 0, 'Missing signed half-tie coverage')
    return {'tensor_exact_double_checks': {name: len(values) for name, values in p.items()},
            'total_coefficients': 1614, 'signed_raw_floor_checks': 65536,
            'full_domain_floor_checks_use_unbounded_integer_algebra': True,
            'finite_hardware_rounding_ranges_checked_separately': True,
            'q6_clip_checks': clipping_checks, 'negative_half_tie_checks': negative_ties,
            'positive_half_tie_checks': positive_ties, 'reachable_prefix_interval_checks': prefix_checks,
            'reachable_physical_prefix_bounds': ranges, 'score_interval_bounds': score_ranges,
            'all_output_scores_exact_multiplier': 2,
            'induction': ['Both hidden banks begin with the same Q6 zero state and consume BOS29.',
                'For every Q6 state and token0..29, all seven exact doubled tensors double each raw encoder/decoder prefix.',
                'Q5 rounding and clipping equal Q4 for every raw integer; all reachable prefixes and rounding additions fit signed16/signed17.',
                'Frozen prompt context therefore remains equal for every finite prompt including SEP27.',
                'For every previous token0..29 and six-bit reply position0..63, decoder Q6 state remains equal.',
                'Every legal output score is exactly doubled without overflow, so strict greater-than order and first-token ties are unchanged.',
                'Greedy feedback, natural EOS28 and forced EOS28 in slot63 follow the same sequence.'],
            'all_prompt_states_inductively_equivalent': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    names = ('physical-weights', 'logical-weights', 'core', 'rom', 'sav', 'native-acceptance', 'output')
    for name in names:
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    require(sys.platform == 'linux', 'Functional verification must execute on SSH Linux')
    resources = {name: (Path('/sys/fs/cgroup') / name).read_text().strip()
                 for name in ('memory.max', 'memory.swap.max', 'memory.swap.current', 'memory.events')}
    require(int(resources['memory.max']) == 17179869184 and int(resources['memory.swap.max']) == 0,
            'Use the task-owned 16 GiB/no-swap CPU framework')
    out = args.output.resolve()
    require(not out.exists(), 'Preserve all existing rescale receipts')
    paths = {name.replace('-', '_'): getattr(args, name.replace('-', '_')).resolve() for name in names[:-1]}
    paths['proof_source'] = Path(__file__).resolve()
    before = {name: sha(path) for name, path in paths.items()}
    started = time.monotonic()
    physical = json.loads(paths['physical_weights'].read_text())
    logical = json.loads(paths['logical_weights'].read_text())
    arithmetic = prove_models(physical, logical)
    native = json.loads(paths['native_acceptance'].read_text())
    require(native.get('passed') is True and native.get('clock_input_only') is True, 'Native acceptance failed or wrong protocol')
    rtl = native.get('independent_rtl_summary', {})
    require(rtl.get('passed') is True, 'Missing passed independent RTL seal')
    require(hashlib.sha256((json.dumps(rtl, indent=2) + '\n').encode()).hexdigest() == native.get('independent_rtl_summary_sha256'),
            'Embedded independent RTL seal digest changed')
    require(rtl.get('oracle_sha256') == native.get('oracle_sha256'), 'RTL/native oracle mismatch')
    role_suffix = {'physical_weights': '/model/weights.json', 'core': '/chat_lm.v', 'rom': '/model/weights.v'}
    bound_roles = {}
    for role, suffix in role_suffix.items():
        # Compare complete suffixes rather than accepting an unrelated same-hash artifact.
        matches = [(name, digest) for name, digest in rtl.get('sources_sha256', {}).items()
                   if ('/' + name.replace('\\', '/').lstrip('/')).endswith(suffix)]
        require(len(matches) == 1 and matches[0][1] == before[role], 'Physical artifact is not bound in RTL/native seal: ' + role)
        bound_roles[role] = matches[0][0]
    matching_savs = [entry for entry in native.get('saved_hardware', [])
                     if entry.get('save_sha256') == before['sav']]
    require(len(matching_savs) == 1 and matching_savs[0].get('passed') is True,
            'Provided SAV is not the exact passed native physical artifact')
    replay = matching_savs[0]
    require(before['sav'] in native.get('frozen_artifacts', {}).values(), 'SAV is missing from native frozen-artifact seal')
    require(replay.get('compared_phases', 0) > 0 and replay.get('defined_control_bit_checks', 0) > 0,
            'Native replay did not compare physical controls')
    status = json.loads(paths['sav'].read_text())['Experiment']['StatusSave']
    status = json.loads(status) if isinstance(status, str) else status
    require(len(status['Elements']) == replay['complete_sav_elements'] <= 10000,
            'Actual whole SAV component count does not match its bounded acceptance')
    source = paths['core'].read_text()
    for name, value in (('HIDDEN', 16), ('WEIGHT_BITS', 5), ('WEIGHT_FRACTION', 4),
                        ('CONDITIONAL', 1), ('INDEPENDENT_CONTEXT', 1), ('MAX_REPLY', 64)):
        match = re.search(r'parameter\s+integer\s+' + name + r'\s*=\s*(\d+)\b', source)
        require(match is not None and int(match[1]) == value, 'Wrong physical core parameter: ' + name)
    require(re.search(r'reply_count\s*>=\s*MAX_REPLY\s*-\s*1', source) is not None, 'Missing physical EOS deadline')
    require(re.search(r'logit_token\s*==\s*26\s*\)\s*\?\s*5\s*\x27d28', source) is not None,
            'Physical output traversal must exclude SEP27/BOS29')
    require(re.search(r'completed_accumulator\s*>\s*best_score', source) is not None, 'Physical argmax must preserve strict ties')
    require(before == {name: sha(path) for name, path in paths.items()}, 'Rescale source/artifact drift')
    report = {'passed': True,
        'scope': 'Exact model arithmetic rescale and immutable existing RTL/native hardware binding only; no new training, quality improvement, synthesis or replay claim',
        'physical_model_sha256': before['physical_weights'], 'logical_model_sha256': before['logical_weights'],
        'physical_format': {'weight_bits': 5, 'weight_fraction_bits': 4},
        'logical_format': {'weight_bits': 6, 'weight_fraction_bits': 5},
        'physical_core_rom_and_sav_unchanged': True, 'native_acceptance_reused_only_for_same_sav': True,
        'logical_model_rejected_unless_all_seven_tensors_exact_double': True,
        'legal_reply_token_ids': LEGAL, 'special_tokens': {'separator': 27, 'eos': 28, 'bos': 29},
        'maximum_outputs_including_eos': 64, 'native_bound_source_roles': bound_roles,
        'native_compared_phases': replay['compared_phases'], 'whole_sav_components': len(status['Elements']),
        'arithmetic': arithmetic, 'new_model_quality_improvement_claim': False,
        'training_completion_claim': False, 'optimizer_steps': 0, 'gpu_work': False,
        'memory_max': 17179869184, 'memory_swap_max': 0, 'resource': resources,
        'cgroup': Path('/proc/self/cgroup').read_text().strip(),
        'sources_sha256': {str(paths[name]): digest for name, digest in before.items()},
        'seconds': round(time.monotonic() - started, 3)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'passed': True, 'output': str(out), 'sha256': sha(out),
                      'physical_model_sha256': before['physical_weights'], 'logical_model_sha256': before['logical_weights'],
                      'whole_sav_components': len(status['Elements']), 'seconds': report['seconds']}, indent=2))


if __name__ == '__main__':
    main()
