# 16 GiB teacher distillation and bounded student training

Both new students completed their full training budgets. The selected candidate
regressed on the original tests and failed the canonical eligibility gate. The
accepted 9051-component model was preserved, with SHA256
`081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc`.
No new model is approved for product replacement.

All training and numerical verification ran on SSH Linux inside the shared
16 GiB `memory.max`, zero-swap parent and its 16 GiB framework leaf. The two
authorized V100 UUIDs were recorded. Framework leaf peak memory was 4,154,114,048
bytes; OOM and OOM-kill counts were zero. The teacher ran first and was stopped
before any student optimizer work. Both V100s were idle again after completion.
Historical teacher page-cache pressure and the parent's kernel peak statistic
are retained verbatim in the resource receipts.

The cached `qwen38-27b` teacher used 30 requests and 13,595 tokens. It produced
110 canonical paraphrase augmentation rows, then 109 actual free-answer rows
without expected answers in the teacher requests. Five rows were excluded by
an approved semantic review before student training, without rewriting labels.
All originals and raw responses remain preserved. The reviewed dataset has
83 training rows and 21 fixed-hash holdout rows, 94 distinct replies, and a mean
reply length of 13.46 characters. Nineteen teacher holdout reply labels do not
appear among the teacher training labels. The original 1583/199/234/5 splits
and targets were unchanged.

| Model | Fixed Q2 diagonal | Actual optimizer seconds | Steps | Canonical complete | Validation complete |
| --- | --- | ---: | ---: | ---: | ---: |
| H24 seed 2045 | 4 / 4 | 1800.014042348 | 88604 | 1 / 5 | 3 / 199 |
| H24 seed 2046 | 3 / 4 | 1800.013663428 | 85487 | 1 / 5 | 8 / 199 |

Each candidate's wall time was about 1802.6 seconds. Evaluation, teacher work,
setup and idle time were excluded from optimizer time. The best checkpoints
were selected at 1200.38 and 1080.32 optimizer seconds, respectively. Seed 2046
was frozen by training canonical counts and fixed validation results at
2026-10-14 04:24:05 UTC, before any independent or teacher holdout evaluation.
Held-out results did not change that choice.

| Frozen model | Original test complete | Original teacher-forced character accuracy | Legacy complete | New teacher holdout complete | New teacher holdout character accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Accepted baseline | 18 / 234 | 55.69% | 3 / 5 | 0 / 21 | 20.97% |
| Seed 2045 | 1 / 234 | 39.87% | 0 / 5 | 0 / 21 | 27.36% |
| Selected seed 2046 | 12 / 234 | 46.04% | 0 / 5 | 0 / 21 | 25.84% |

Character accuracy uses all 30 teacher-forced logits, matching the accepted
baseline definition. Complete replies use autoregressive greedy generation over
the 28 legal output tokens and require natural EOS plus exact text. Improved
teacher holdout character scores do not demonstrate improved complete generation:
both new models and the baseline completed zero teacher holdout replies.

CPU and V100 forward proofs each passed 4,445,280 exact hidden-value checks,
5,556,600 exact logit checks, and 192 natural greedy generations across
H16/H24/H32 and both residual diagonals. Sparse masks, fixed diagonals,
effective coefficient precision, saturated gradients and discarded auxiliary
heads were also checked. Source and dataset hashes remained frozen throughout.
These results establish arithmetic consistency, not model quality or final SAV
area. Actual learned SAV area and physical equivalence remain separate gates;
the rejected students are not promoted using the earlier synthetic 9301 probe.

The two old interrupted experiments also finished only their confirmed remaining
budgets: dense 59.972965984 seconds and recurrent 226.053878537 seconds, reaching
cumulative totals 1800.002826555 and 1800.005629410 seconds. Their failed phases
and provenance remain preserved. The dense selected weights matched the accepted
test result; the recurrent result remained worse and was not promoted.

Evidence: [frozen selection](student-run-001/validation-selection.json),
[held-out report](student-run-001/final-evaluation/heldout-report.json),
[resource receipt](student-run-001/training-cgroup-final.json),
[reviewed teacher report](teacher-run-001/teacher-data-reviewed/teacher-data-report.json),
[original teacher report](teacher-run-001/teacher-data/teacher-data-report.json).
