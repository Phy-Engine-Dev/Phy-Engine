#!/usr/bin/env python3
"""Generate bounded offline data from the user's cached local teacher.

Stage one supplies paraphrases with canonical TRAIN targets for augmentation.
Stage two asks the teacher to answer the new questions without target answers.
All existing held-out prompts are blocked before any generated row is accepted.
This is supervised hard-label distillation, not distribution/KL distillation.
"""
from __future__ import annotations
import argparse
import collections
import datetime as dt
import hashlib
import ipaddress
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def normalized(text):
    if not isinstance(text, str):
        return None
    text = text.lower().strip()
    if any(ord(character) > 127 or character.isdigit() for character in text):
        return None
    text = re.sub(r"[.,!?;:\"'()\-]", ' ', text)
    text = ' '.join(text.split())
    return text if text and re.fullmatch('[a-z ]+', text) else None

def json_object(content):
    content = re.sub(r'<think>.*?</think>', '', content, flags=re.S).strip()
    if content.startswith('```'):
        content = re.sub(r'^```(?:json)?\s*', '', content)
        content = re.sub(r'\s*```$', '', content)
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find('{'), content.rfind('}')
        if start >= 0 and end > start:
            return json.loads(content[start:end + 1])
        raise

def request_json(url, payload, timeout):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--model', default='qwen38-27b')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--target-examples', type=int, default=128)
    parser.add_argument('--max-requests', type=int, default=16)
    parser.add_argument('--answer-max-requests', type=int, default=16)
    parser.add_argument('--max-output-tokens', type=int, default=1024)
    parser.add_argument('--timeout', type=float, default=180.)
    parser.add_argument('--samples-per-request', type=int, default=8)
    args = parser.parse_args()
    endpoint = urllib.parse.urlparse(args.base_url)
    assert endpoint.scheme == 'http' and endpoint.hostname
    host = endpoint.hostname
    assert host in ('localhost', 'host.docker.internal') or ipaddress.ip_address(host).is_private
    assert 1 <= args.target_examples <= 512
    assert 1 <= args.max_requests <= 64
    assert 1 <= args.answer_max_requests <= 64
    assert 1 <= args.samples_per_request <= 16
    assert 64 <= args.max_output_tokens <= 2048
    args.output.mkdir(parents=True, exist_ok=True)
    raw = args.output / 'raw'; raw.mkdir(exist_ok=True)
    corpus_file = ROOT / 'model/training_corpus.tsv'
    corpus = sorted({tuple(line.split('\t')) for line in corpus_file.read_text().splitlines()
                     if line and not line.startswith('#')})
    assert collections.Counter(row[0] for row in corpus) == {
        'train': 1583, 'validation': 199, 'test': 234, 'legacy_holdout': 5}
    heldout = {prompt for split, prompt, _ in corpus if split != 'train'}
    training = {prompt: reply for split, prompt, reply in corpus if split == 'train'}
    groups = collections.defaultdict(list)
    for split, prompt, reply in corpus:
        if split == 'train' and len(prompt) <= 48 and len(reply) <= 32:
            groups[reply].append(prompt)
    # Cover common domains, instead of repeating the five demonstrations.
    domains = sorted(groups, key=lambda reply: (-len(groups[reply]), reply))[:32]
    models = request_json(args.base_url.rstrip('/') + '/models', None, args.timeout)
    assert args.model in {model['id'] for model in models['data']}
    (args.output / 'teacher-models.json').write_text(json.dumps(models, indent=2) + '\n')
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    accepted = []; seen = set(training) | heldout
    rejected = collections.Counter(); request_log = []; tokens = collections.Counter()
    for request_index in range(args.max_requests):
        if len(accepted) >= args.target_examples:
            break
        replies = [domains[(request_index * 2 + offset) % len(domains)] for offset in range(2)]
        topics = [{'reply': reply,
                   'examples': sorted(groups[reply], key=lambda prompt: (len(prompt), prompt))[:3]}
                  for reply in replies]
        instruction = (
            'Create short natural English chat questions for training a tiny character language model. '
            'Return one JSON object with a samples array. Each sample has prompt and reply strings. '
            'Use only lowercase English letters and spaces. No digits, punctuation, explanations or thinking. '
            'Each prompt must be at most forty eight characters and must naturally call for the exact answer below. '
            'Vary the meaning preserving wording, without adding greetings or please to every question. '
            f'Produce {args.samples_per_request} distinct new questions, split equally across the two topics. '
            'For each question, copy exactly the supplied reply for its topic. '
            f'Topic seeds: {json.dumps(topics)}. '
            'Do not repeat the examples. Return only valid JSON.'
        )
        payload = dict(model=args.model,
                       messages=[{'role': 'system', 'content': 'You write concise supervised language model training data.'},
                                 {'role': 'user', 'content': instruction}],
                       temperature=.75, top_p=.9, max_tokens=args.max_output_tokens,
                       chat_template_kwargs={'enable_thinking': False})
        before = time.monotonic(); utc = dt.datetime.now(dt.timezone.utc).isoformat()
        (raw / f'{request_index:03d}-request.json').write_text(json.dumps(payload, indent=2) + '\n')
        count_before = len(accepted)
        try:
            response = request_json(args.base_url.rstrip('/') + '/chat/completions', payload, args.timeout)
            (raw / f'{request_index:03d}-response.json').write_text(json.dumps(response, indent=2) + '\n')
            usage = response.get('usage', {})
            tokens.update({key: usage.get(key, 0) for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')})
            content = response['choices'][0]['message']['content']
            rows = json_object(content)['samples']
            if not isinstance(rows, list):
                raise ValueError('samples must be an array')
            for row in rows:
                if len(accepted) >= args.target_examples:
                    break
                prompt, answer = normalized(row.get('prompt')), normalized(row.get('reply'))
                if prompt is None or answer is None:
                    rejected['non_ascii_or_invalid_alphabet'] += 1
                elif len(prompt) > 48 or len(answer) > 32:
                    rejected['too_long'] += 1
                elif prompt in heldout:
                    rejected['heldout_prompt_blocked'] += 1
                elif prompt in seen:
                    rejected['duplicate_prompt'] += 1
                elif answer not in replies:
                    rejected['canonical_target_mismatch'] += 1
                else:
                    accepted.append(dict(split='train', prompt=prompt, reply=answer,
                                         source='cached_teacher_hard_label', request=request_index,
                                         topic_reply=answer))
                    seen.add(prompt)
            status = 'ok'
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            status = 'error'
            rejected['request_or_json_error'] += 1
            (raw / f'{request_index:03d}-error.txt').write_text(str(error) + '\n')
        entry = dict(stage='canonical_paraphrase_augmentation', request=request_index, started_utc=utc,
                     wall_seconds=time.monotonic() - before, topic_replies=replies,
                     accepted=len(accepted) - count_before,
                     cumulative_accepted=len(accepted), status=status)
        request_log.append(entry); print(json.dumps(entry), flush=True)
        (args.output / 'canonical-augmentation-pairs.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in accepted))
    assert not heldout.intersection(row['prompt'] for row in accepted)
    assert len({row['prompt'] for row in accepted}) == len(accepted)
    canonical = accepted
    distilled = []
    answered_ids = set()
    canonical_matches = 0
    batches = [canonical[index:index + args.samples_per_request]
               for index in range(0, len(canonical), args.samples_per_request)]
    for answer_index, batch in enumerate(batches[:args.answer_max_requests]):
        queries = [{'id': answer_index * args.samples_per_request + index,
                    'question': row['prompt']} for index, row in enumerate(batch)]
        # No expected or canonical answers are supplied in this stage.
        instruction = (
            'Answer these chat questions naturally and helpfully. Each answer must be a very short phrase '
            'of at most thirty two characters, using only lowercase English letters and spaces. '
            'Do not introduce a model brand or an explanation. No digits or punctuation inside answers. '
            'Return one JSON object with a samples array; each item contains the exact integer id '
            'and a reply string. Answer the question itself. Do not copy its wording. '
            f'Questions: {json.dumps(queries)}'
        )
        payload = dict(model=args.model,
                       messages=[{'role': 'system', 'content': 'You provide concise accurate answers for offline student model training.'},
                                 {'role': 'user', 'content': instruction}],
                       temperature=.2, top_p=.9, max_tokens=args.max_output_tokens,
                       chat_template_kwargs={'enable_thinking': False})
        (raw / f'answer-{answer_index:03d}-request.json').write_text(json.dumps(payload, indent=2) + '\n')
        before = time.monotonic(); utc = dt.datetime.now(dt.timezone.utc).isoformat()
        before_count = len(distilled)
        allowed = {row['id']: question for row, question in zip(queries, batch)}
        try:
            response = request_json(args.base_url.rstrip('/') + '/chat/completions', payload, args.timeout)
            (raw / f'answer-{answer_index:03d}-response.json').write_text(json.dumps(response, indent=2) + '\n')
            usage = response.get('usage', {})
            tokens.update({key: usage.get(key, 0) for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')})
            rows = json_object(response['choices'][0]['message']['content'])['samples']
            if not isinstance(rows, list): raise ValueError('samples must be an array')
            for row in rows:
                identifier = row.get('id')
                if not isinstance(identifier, int) or isinstance(identifier, bool) or identifier not in allowed:
                    rejected['unknown_answer_id'] += 1; continue
                if identifier in answered_ids:
                    rejected['duplicate_answer_id'] += 1; continue
                answer = normalized(row.get('reply'))
                if answer is None or len(answer) > 32:
                    rejected['invalid_or_overlength_true_teacher_answer'] += 1; continue
                question = allowed[identifier]
                assert question['prompt'] not in heldout
                if {answer, question['reply']} == {'yes', 'no'}:
                    rejected['contradictory_yes_no_label'] += 1; continue
                split = 'teacher_holdout' if int(hashlib.sha256(question['prompt'].encode()).hexdigest(), 16) % 5 == 0 else 'train'
                distilled.append(dict(split=split, prompt=question['prompt'], reply=answer,
                                      source='cached_teacher_unprompted_hard_answer',
                                      answer_request=answer_index, id=identifier,
                                      canonical_augmentation_reply=question['reply'],
                                      canonical_answer_was_given_to_teacher=False))
                canonical_matches += answer == question['reply']
                answered_ids.add(identifier)
            status = 'ok'
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            status = 'error'; rejected['answer_request_or_json_error'] += 1
            (raw / f'answer-{answer_index:03d}-error.txt').write_text(str(error) + '\n')
        entry = dict(stage='true_teacher_answer_distillation', request=answer_index,
                     started_utc=utc, wall_seconds=time.monotonic() - before,
                     accepted=len(distilled) - before_count,
                     cumulative_accepted=len(distilled), status=status)
        request_log.append(entry); print(json.dumps(entry), flush=True)
        (args.output / 'teacher-pairs.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in distilled))
    (args.output / 'teacher-pairs.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in distilled))
    teacher_training = [row for row in distilled if row['split'] == 'train']
    teacher_holdout = [row for row in distilled if row['split'] == 'teacher_holdout']
    assert not {row['prompt'] for row in teacher_training}.intersection(row['prompt'] for row in teacher_holdout)
    assert not {row['prompt'] for row in distilled}.intersection(training)
    (args.output / 'teacher-train.tsv').write_text(''.join(f"train\t{row['prompt']}\t{row['reply']}\n" for row in teacher_training))
    (args.output / 'teacher-holdout.tsv').write_text(''.join(f"teacher_holdout\t{row['prompt']}\t{row['reply']}\n" for row in teacher_holdout))
    (args.output / 'canonical-augmentation-train.tsv').write_text(''.join(f"train\t{row['prompt']}\t{row['reply']}\n" for row in canonical))
    report = dict(passed=bool(distilled), teacher_model=args.model,
                  teacher_endpoint=args.base_url, start_utc=started,
                  end_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                  requested_examples=args.target_examples, accepted_examples=len(distilled),
                  canonical_paraphrase_examples=len(canonical), true_teacher_answer_examples=len(distilled),
                  teacher_training_examples=len(teacher_training), teacher_holdout_examples=len(teacher_holdout),
                  true_teacher_answers_matching_canonical=canonical_matches,
                  true_teacher_literal_label_differences=len(distilled) - canonical_matches,
                  exact_original_prompt_label_conflicts=0,
                  label_difference_note='Literal answer differences may be valid paraphrases or new knowledge, not automatic contradictions. Original rows and labels remain unchanged; explicit yes/no reversals are rejected. Review semantic quality before student training.',
                  request_limit=args.max_requests + args.answer_max_requests,
                  paraphrase_request_limit=args.max_requests, answer_request_limit=args.answer_max_requests,
                  actual_requests=len(request_log),
                  output_token_limit_per_request=args.max_output_tokens,
                  usage_tokens=dict(tokens), rejected=dict(rejected), requests=request_log,
                  technique='Stage1canonical paraphrase augmentation; stage2true offline hard-answer distillation without supplying target answers; no teacher probability/KL distillation.',
                  heldout_prompts_blocked=len(heldout), heldout_overlap=0,
                  original_split_examples=dict(collections.Counter(row[0] for row in corpus)),
                  canonical_targets='Stage1only: short existing TRAIN replies. Stage2answers are teacher-generated without targets. Original validation, independent and legacy targets remain unchanged.',
                  teacher_runtime_dependency=False,
                  teacher_holdout_rule='SHA256(normalized question) modulo5 equals0; fixed before any student training, never used for model selection.',
                  corpus_sha256=sha256(corpus_file), script_sha256=sha256(Path(__file__)),
                  fixed_splits_sha256=hashlib.sha256(('\n'.join('\t'.join(row) for row in corpus) + '\n').encode()).hexdigest(),
                  teacher_pairs_sha256=sha256(args.output / 'teacher-pairs.jsonl'),
                  canonical_augmentation_sha256=sha256(args.output / 'canonical-augmentation-train.tsv'),
                  training_tsv_sha256=sha256(args.output / 'teacher-train.tsv'))
    report['teacher_holdout_tsv_sha256'] = sha256(args.output / 'teacher-holdout.tsv')
    report['answer_diversity'] = {
        'distinct_teacher_replies': len({row['reply'] for row in distilled}),
        'distinct_training_teacher_replies': len({row['reply'] for row in teacher_training}),
        'distinct_holdout_teacher_replies': len({row['reply'] for row in teacher_holdout}),
        'holdout_labels_unseen_in_teacher_training': len({row['reply'] for row in teacher_holdout} - {row['reply'] for row in teacher_training}),
        'reply_character_length_histogram': dict(sorted(collections.Counter(len(row['reply']) for row in distilled).items())),
        'prompt_character_length_histogram': dict(sorted(collections.Counter(len(row['prompt']) for row in distilled).items())),
        'mean_reply_characters': (sum(len(row['reply']) for row in distilled) / len(distilled) if distilled else 0.)}
    (args.output / 'teacher-data-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'requests'}, indent=2), flush=True)

if __name__ == '__main__':
    main()
