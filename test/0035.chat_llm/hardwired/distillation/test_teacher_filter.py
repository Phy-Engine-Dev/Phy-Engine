#!/usr/bin/env python3
"""A local fixture proves teacher output cannot enter the held-out prompt splits."""
from __future__ import annotations
import argparse
import hashlib
import http.server
import json
import re
import subprocess
import sys
import threading
from pathlib import Path

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name('generate_teacher_data.py')
    root = script.resolve().parents[2]
    corpus = sorted({tuple(line.split('\t')) for line in
                     (root / 'model/training_corpus.tsv').read_text().splitlines() if line})
    chosen = {split: next(prompt for kind, prompt, _ in corpus if kind == split)
              for split in ('train', 'validation', 'test', 'legacy_holdout')}
    def choose_question(prefix, remainder):
        for index in range(676):
            suffix = chr(ord('a') + index % 26) + chr(ord('a') + index // 26)
            prompt = prefix + suffix
            if (int(hashlib.sha256(prompt.encode()).hexdigest(), 16) % 5 == 0) == remainder:
                assert prompt not in {item for _, item, _ in corpus}
                return prompt
        raise AssertionError('fixture could not find fixed-hash question')
    good = choose_question('a unique teacher train question ', False)
    new_holdout = choose_question('an independent teacher question ', True)
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def reply(self, payload):
            data = json.dumps(payload).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        def do_GET(self):
            self.reply({'data': [{'id': 'qwen38-27b'}]})
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            user = request['messages'][-1]['content']
            if 'Topic seeds:' in user:
                topics = json.loads(user.split('Topic seeds: ', 1)[1].split('. Do not repeat', 1)[0])
                target = topics[0]['reply']
                prompts = [chosen['validation'], chosen['test'], chosen['legacy_holdout'],
                           chosen['train'], '你好', 'say 123', 'a' * 49, good, good, new_holdout]
                samples = [{'prompt': prompt, 'reply': target} for prompt in prompts]
            else:
                assert 'Every reply' not in user and 'Topic seeds' not in user
                questions = json.loads(user.split('Questions: ', 1)[1])
                samples = [{'id': row['id'], 'reply': 'a true teacher answer'} for row in questions]
            content = json.dumps({'samples': samples})
            self.reply({'model': 'fixture-only-no-real-teacher', 'choices': [{'message': {'content': content}}],
                        'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        result = subprocess.run([sys.executable, str(script), '--base-url', f'http://127.0.0.1:{server.server_port}/v1',
                                 '--output', str(args.output / 'fixture-data'), '--target-examples', '8',
                                 '--max-requests', '1'], capture_output=True, text=True, check=True)
    finally:
        server.shutdown(); server.server_close(); thread.join()
    report = json.loads((args.output / 'fixture-data/teacher-data-report.json').read_text())
    assert report['accepted_examples'] == 2 and report['heldout_overlap'] == 0
    assert report['rejected'] == {'heldout_prompt_blocked': 3, 'duplicate_prompt': 2,
                                 'non_ascii_or_invalid_alphabet': 2, 'too_long': 1}
    rows = [json.loads(line) for line in (args.output / 'fixture-data/teacher-pairs.jsonl').read_text().splitlines()]
    assert rows[0]['prompt'] == good and rows[0]['split'] == 'train'
    assert rows[0]['reply'] == 'a true teacher answer'
    assert rows[0]['canonical_answer_was_given_to_teacher'] is False
    assert report['canonical_paraphrase_examples'] == report['true_teacher_answer_examples'] == 2
    assert report['teacher_training_examples'] == report['teacher_holdout_examples'] == 1
    assert rows[1]['prompt'] == new_holdout and rows[1]['split'] == 'teacher_holdout'
    receipt = dict(passed=True, fixture_only=True, actual_teacher_called=False,
                   blocked_validation_prompts=1, blocked_independent_prompts=1, blocked_legacy_prompts=1,
                   duplicate_prompts_rejected=2, invalid_alphabet_rejected=2, overlength_rejected=1,
                   accepted_training_examples=1, new_teacher_holdout_examples=1, heldout_overlap=0,
                   true_teacher_answer_without_target_supplied=True,
                   generator_sha256=hashlib.sha256(script.read_bytes()).hexdigest())
    (args.output / 'filter-fixture-report.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt))

if __name__ == '__main__':
    main()
