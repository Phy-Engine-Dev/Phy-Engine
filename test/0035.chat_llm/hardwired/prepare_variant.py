#!/usr/bin/env python3
"""Stage an isolated fixed-weight chat variant for existing physical proofs.

This writes test/reference sources only. All actual inference remains inside
the supplied synthesizable core. Use this on the Linux validation host.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--core', type=Path, required=True)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    base, core, weights_file, output = (p.resolve() for p in
                                       (args.baseline, args.core, args.weights, args.output))
    assert not output.exists(), 'Do not overwrite a live variant or its oracle.'
    target = output / 'test/0035.chat_llm'
    model = target / 'model'
    model.mkdir(parents=True)
    for name in ('chat_byte_input.v', 'chat_byte_input_tb.v',
                 'chat_byte_terminal.v', 'chat_byte_terminal_tb.v',
                 'chat_lm_tb.v', 'chat_top_tb.v', 'run_rtl_tests.py',
                 'train_model.py', 'byte_terminal_reference.py'):
        shutil.copy2(base / name, target / name)
    top = (base / 'chat_top.v').read_text()
    assert '`include "model/weights.v"' in top
    (target / 'chat_top.v').write_text(top.replace('`include "model/weights.v"\n', ''))
    shutil.copy2(core, target / 'chat_lm.v')
    shutil.copy2(weights_file, model / 'weights.json')
    shutil.copy2(base / 'model/corpus.tsv', model / 'corpus.tsv')
    # The old test runner explicitly compiles this filename. No coefficient
    # module is defined or read by this variant's RTL.
    (model / 'weights.v').write_text('// Fixed coefficients are embedded in chat_lm.v.\n')

    spec = importlib.util.spec_from_file_location('chat_integer_spec', base / 'train_model.py')
    reference = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reference)
    weights = json.loads(weights_file.read_text())
    prompts = ['hi', 'hello', 'how are you', 'who are you', 'thanks',
               'one plus one', 'bye', 'i feel tired', 'hello there']
    # Include an actually nonterminating learned trajectory when available;
    # this checks the hardware deadline independently of quality scoring.
    probes = ['what is a computer', 'what is language', 'why',
              'tell me a story', 'z', 'zzzz', 'qwerty', 'unknown question']
    forced = next((p for p in probes if not reference.integer_reply(weights, p)['terminated']), None)
    if forced is not None:
        prompts.append(forced)
    vectors, lines = [], ['// Independent exact-integer fixed-weight hardware vectors.']
    for prompt in prompts:
        result = reference.hardware_reply(weights, prompt)
        tokens = reference.encode(prompt) + [reference.SEP]
        vectors.append({'prompt': prompt, 'input_tokens': tokens,
                        'output_tokens': result['tokens'], 'text': result['text'],
                        'hardware_forced_eos': result['forced_by_length']})
        lines += ['clear_model;', '// ' + prompt]
        lines += ["feed(5'd%d);" % token for token in tokens]
        lines += ['begin_generation;']
        lines += ["expect_token(5'd%d);" % token for token in result['tokens']]
        lines += ['finish_generation;']
    (model / 'test_vectors.vh').write_text('\n'.join(lines) + '\n')
    (model / 'test_vectors.json').write_text(json.dumps(vectors, indent=2) + '\n')
    metadata = {'kind': 'isolated fixed-weight hardware verification variant',
                'weights_sha256': sha(weights_file), 'core_sha256': sha(core),
                'hidden': weights['hidden'], 'forced_deadline_prompt': forced,
                'coefficient_rom_module_present': False}
    (model / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    sources = {str(path.relative_to(output)): sha(path)
               for path in sorted(target.rglob('*')) if path.is_file()}
    receipt = {'passed': True, 'baseline': str(base), 'core': str(core),
               'weights': str(weights_file), 'sources_sha256': sources,
               'vector_turns': len(vectors), 'forced_deadline_prompt': forced}
    (output / 'variant-source-manifest.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'staged_repo': str(output), 'core_sha256': sha(core),
                      'weights_sha256': sha(weights_file), 'turns': len(vectors),
                      'forced_deadline_prompt': forced}, indent=2))


if __name__ == '__main__':
    main()
