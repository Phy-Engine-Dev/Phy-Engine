#!/usr/bin/env python3
"""Evaluate immutable selected weights only after cross-seed validation selection.

Fixed-residual Wh coefficients are consumed literally; they are never narrowed
to learned_weight_bits. Additional teacher holdout data never rank candidates.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'hardwired'))
import train_model_torch as base
import finetune_context_torch as conditional
from model_contract import validate_model
import torch

class FrozenNetwork(torch.nn.Module):
    def __init__(self, weights):
        super().__init__(); contract = validate_model(weights); self.hidden = contract['hidden']
        if not contract['conditional_decoder'] and any(name in weights for name in ('wp', 'wc')):
            raise ValueError('nonconditional decoder unexpectedly contains conditional matrices; refusing ambiguous inference')
        self.names = ['wx', 'wh', 'bh', 'wo', 'bo']
        self.conditional = contract['conditional_decoder']
        if self.conditional: self.names += ['wp', 'wc']
        for name in self.names:
            value = weights.get(name, weights['wh']) if name == 'wc' else weights[name]
            self.register_buffer(name, torch.tensor(value, dtype=torch.float32) / weights['weight_scale'])
        self.auxiliary = torch.nn.Identity()

    def effective(self, _qat):
        return tuple(getattr(self, name) for name in self.names)

    activate = staticmethod(conditional.Network.activate)
    encode = conditional.Network.encode
    step = base.Network.step

    def forward(self, inputs, *args):
        if self.conditional:
            return conditional.Network.forward(self, inputs, *args)
        return base.Network.forward(self, inputs, *args)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--selection', type=Path, required=True)
    parser.add_argument('--teacher-holdout', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--device', default='cpu')
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1); torch.backends.cuda.matmul.allow_tf32 = False
    selection = json.loads(args.selection.read_text())
    assert selection['selection_uses_only_train_and_validation']
    assert selection['teacher_holdout_sha256'] == digest(args.teacher_holdout)
    original = [line.split('\t') for line in (ROOT / 'model/corpus.tsv').read_text().splitlines()
                if line and not line.startswith('#')]
    corpus = base.make_corpus(original)
    splits = {name: [row for row in corpus if row[0] == name] for name in ('test', 'legacy_holdout')}
    splits['teacher_holdout'] = [tuple(line.split('\t')) for line in args.teacher_holdout.read_text().splitlines() if line]
    device = torch.device(args.device)
    entries = [{'kind': 'accepted_baseline', 'weights': str(ROOT / 'model/weights.json'),
                'weights_sha256': selection['accepted_baseline_sha256']}]
    entries += [dict(kind='candidate', **entry) for entry in selection['candidates']]
    reports = []
    for entry in entries:
        path = Path(entry['weights'])
        if not path.is_absolute(): path = args.selection.parent / path
        assert digest(path) == entry['weights_sha256']
        weights = json.loads(path.read_text()); network = FrozenNetwork(weights).to(device)
        evaluate = conditional.evaluate if network.conditional else base.evaluate
        report = dict(kind=entry['kind'], weights_sha256=entry['weights_sha256'],
                      seed=entry.get('seed'), selected_before_heldout=(entry.get('seed') == selection['selected_seed']),
                      teacher_forced_scope='30 logits includingSEP/BOS; same definition as the accepted baseline',
                      greedy_scope='28 legal output tokens excludingSEP/BOS; naturalEOS and literal complete reply required')
        for name, rows in splits.items(): report[{'test': 'independent_test'}.get(name, name)] = evaluate(network, rows, device)
        reports.append(report)
    baseline = reports[0]
    selected = next(report for report in reports[1:] if report['seed'] == selection['selected_seed'])
    selected_not_worse = (selected['independent_test']['next_token_accuracy'] >= baseline['independent_test']['next_token_accuracy']
                          and selected['independent_test']['exact_complete_replies'] >= baseline['independent_test']['exact_complete_replies'])
    selected_improved = selected_not_worse and (
        selected['independent_test']['next_token_accuracy'] > baseline['independent_test']['next_token_accuracy']
        or selected['independent_test']['exact_complete_replies'] > baseline['independent_test']['exact_complete_replies'])
    not_worse = lambda name: (selected[name]['next_token_accuracy'] >= baseline[name]['next_token_accuracy']
                             and selected[name]['exact_complete_replies'] >= baseline[name]['exact_complete_replies'])
    regressions = [dict(dataset=name, metric=metric,
                        baseline=baseline[name][metric], selected=selected[name][metric])
                   for name in ('independent_test', 'legacy_holdout', 'teacher_holdout')
                   for metric in ('next_token_accuracy', 'exact_complete_replies')
                   if selected[name][metric] < baseline[name][metric]]
    result = dict(passed=True, selection_manifest_sha256=digest(args.selection),
                  selected_seed=selection['selected_seed'],
                  choice_frozen_before_any_heldout_evaluation=True,
                  selected_not_worse_than_accepted_original_test=selected_not_worse,
                  selected_has_measured_original_test_improvement=selected_improved,
                  legacy_not_worse=not_worse('legacy_holdout'),
                  new_teacher_holdout_not_worse=not_worse('teacher_holdout'),
                  measured_regressions=regressions,
                  canonical_product_eligible=selection['canonical_product_eligible'],
                  quality_eligible_for_further_hardware_acceptance=selected_not_worse and selection['canonical_product_eligible'],
                  final_actual_sav_area_and_equivalence_still_required=True, reports=reports)
    (args.output / 'heldout-report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'reports'}), flush=True)
    print(json.dumps([{key: ({name: value for name, value in val.items() if name != 'outputs'}
                             if isinstance(val, dict) else val) for key, val in report.items()} for report in reports]), flush=True)

if __name__ == '__main__':
    main()
