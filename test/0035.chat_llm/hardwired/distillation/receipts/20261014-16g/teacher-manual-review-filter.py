#!/usr/bin/env python3
"""Apply the approved pretraining semantic review; never rewrite teacher labels."""
from __future__ import annotations
import argparse
import collections
import datetime as dt
import hashlib
import json
import shutil
from pathlib import Path

EXCLUSIONS = {
    45: ('behind the clouds', 'Unsupported factual inference: the question supplies no observation that establishes the moon is behind clouds.'),
    99: ('green', 'Student persona conflict: the unchanged original Tiny Chat corpus fixes the preferred color as blue.'),
    100: ('red', 'Student persona conflict: the unchanged original Tiny Chat corpus fixes the preferred color as blue.'),
    101: ('purple', 'Student persona conflict: the unchanged original Tiny Chat corpus fixes the preferred color as blue.'),
    105: ('a machine that thinks', 'Unreliable literal definition: a computer processes information; this target substitutes an unsupported claim of thinking.'),
}

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    import sys
    sys.path.insert(0, '/workspace/test/0035.chat_llm/hardwired/distillation')
    from resource_guard import training_memory_receipt
    memory = training_memory_receipt()
    args.output.mkdir(parents=True, exist_ok=False)
    report_path = args.input / 'teacher-data-report.json'
    report = json.loads(report_path.read_text())
    pairs_path = args.input / 'teacher-pairs.jsonl'
    rows = [json.loads(line) for line in pairs_path.read_text().splitlines()]
    assert report['passed'] and len(rows) == report['accepted_examples'] == 109
    assert digest(pairs_path) == report['teacher_pairs_sha256']
    assert len({row['id'] for row in rows}) == len(rows)
    excluded = []; kept = []
    for row in rows:
        if row['id'] in EXCLUSIONS:
            expected, reason = EXCLUSIONS[row['id']]
            assert row['reply'] == expected
            excluded.append(dict(**row, manual_exclusion_reason=reason))
        else:
            kept.append(row)
        assert row['canonical_answer_was_given_to_teacher'] is False
        assert (int(hashlib.sha256(row['prompt'].encode()).hexdigest(), 16) % 5 == 0) == (row['split'] == 'teacher_holdout')
    assert {row['id'] for row in excluded} == set(EXCLUSIONS)
    training = [row for row in kept if row['split'] == 'train']
    holdout = [row for row in kept if row['split'] == 'teacher_holdout']
    assert len(training) == 83 and len(holdout) == 21
    # The full original rows, raw model responses and original report remain
    # available beside the reviewed rows. No original file is modified.
    shutil.copy2(report_path, args.output / 'original-teacher-data-report.json')
    shutil.copy2(pairs_path, args.output / 'original-teacher-pairs.jsonl')
    shutil.copytree(args.input / 'raw', args.output / 'raw')
    for filename in ('teacher-models.json', 'canonical-augmentation-pairs.jsonl'):
        if (args.input / filename).exists(): shutil.copy2(args.input / filename, args.output / filename)
    shutil.copy2(Path(__file__), args.output / 'manual-review-filter.py')
    (args.output / 'manual-exclusions.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in excluded))
    (args.output / 'teacher-pairs.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in kept))
    for filename, selected in [('teacher-train.tsv', training), ('teacher-holdout.tsv', holdout)]:
        (args.output / filename).write_text(''.join('\t'.join((row['split'], row['prompt'], row['reply'])) + '\n' for row in selected))
    train_labels = {row['reply'] for row in training}
    held_labels = {row['reply'] for row in holdout}
    report.update(accepted_examples=len(kept), true_teacher_answer_examples=len(kept),
                  teacher_training_examples=len(training), teacher_holdout_examples=len(holdout),
                  raw_true_teacher_answer_examples=len(rows), manual_excluded_examples=len(excluded),
                  true_teacher_answers_matching_canonical=sum(row['reply'] == row['canonical_augmentation_reply'] for row in kept),
                  true_teacher_literal_label_differences=sum(row['reply'] != row['canonical_augmentation_reply'] for row in kept),
                  training_tsv_sha256=digest(args.output / 'teacher-train.tsv'),
                  teacher_holdout_tsv_sha256=digest(args.output / 'teacher-holdout.tsv'),
                  teacher_pairs_sha256=digest(args.output / 'teacher-pairs.jsonl'),
                  answer_diversity=dict(distinct_teacher_replies=len(train_labels | held_labels),
                      distinct_training_teacher_replies=len(train_labels),
                      distinct_holdout_teacher_replies=len(held_labels),
                      holdout_labels_unseen_in_teacher_training=len(held_labels - train_labels),
                      reply_character_length_histogram=dict(sorted(collections.Counter(len(row['reply']) for row in kept).items())),
                      prompt_character_length_histogram=dict(sorted(collections.Counter(len(row['prompt']) for row in kept).items())),
                      mean_reply_characters=sum(len(row['reply']) for row in kept) / len(kept)),
                  manual_quality_review=dict(
                      reviewed_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                      reviewed_before_student_training=True, no_student_predictions_or_scores_used=True,
                      labels_rewritten=0, original_corpus_changed=False, original_hash_partition_preserved=True,
                      excluded_ids=sorted(EXCLUSIONS), excluded_train_examples=3, excluded_holdout_examples=2,
                      source_directory=str(args.input), original_teacher_pairs_sha256=digest(pairs_path),
                      original_teacher_report_sha256=digest(report_path),
                      review_script_sha256=digest(args.output / 'manual-review-filter.py'),
                      manual_exclusions_sha256=digest(args.output / 'manual-exclusions.jsonl'),
                      reason='Approved semantic review excludes contradictory student persona colors and unsupported factual statements uniformly before training, without replacing actual teacher answers.'),
                  review_memory_cgroup=memory)
    (args.output / 'teacher-data-report.json').write_text(json.dumps(report, indent=2) + '\n')
    assert digest(report_path) == report['manual_quality_review']['original_teacher_report_sha256']
    assert digest(pairs_path) == report['manual_quality_review']['original_teacher_pairs_sha256']
    print(json.dumps({key: report[key] for key in ('passed', 'accepted_examples', 'teacher_training_examples', 'teacher_holdout_examples', 'answer_diversity', 'manual_quality_review', 'review_memory_cgroup')}, indent=2))

if __name__ == '__main__':
    main()
