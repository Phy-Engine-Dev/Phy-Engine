# Conditional continuation: completed, no new model promotion

The two V100 students each completed 1,800 actual synchronized optimizer
seconds in parallel under the shared Linux **16 GiB memory.max / zero swap**
parent. Setup, forward proof, evaluation and checkpoint I/O did not count as
training. Original accepted weights SHA256
`081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc`
remained unchanged.

| Candidate | Precision / teacher repeat | Actual optimizer seconds | Steps | Selected checkpoint |
|---|---|---:|---:|---:|
| Seed 2047 | H16 int5/Q4 / 1 | 1800.002804338 | 93,351 | 0 seconds |
| Seed 2048 | H16 int6/Q5 / 2 | 1800.001633757 | 92,477 | 0 seconds |

All seven learned tensors, including the accepted independent Wc, were restored
at initialization. The Q5 candidate doubled each Q4 integer and its scale
exactly. Independent CPU and V100 proofs checked 8,478,720 hidden values,
15,897,600 logits and 64 natural greedy replies per proof, including full-range
odd Q5 coefficients, all 30 previous tokens and all 64 positions. Both passed.
The auxiliary classifier remained training-only. No reply table, keyword
classifier, pruning, fixed diagonal or runtime teacher was introduced.

The reviewed genuine teacher-answer dataset was fixed at 83 training / 21 hash
holdout pairs. The original 1,583 / 199 / 234 / 5 split and all original targets
were preserved. Teacher generation was already complete and unloaded before
this round; no further teacher calls or training extensions occurred.

| Original validation metric | Initial / selected | Final current 2047 | Final current 2048 |
|---|---:|---:|---:|
| Canonical complete replies | 5/5 | 5/5 | 5/5 |
| Complete replies | 25/199 | 13/199 | 22/199 |
| Teacher-forced correct characters | 1812/3071 | 1891/3071 | 1994/3071 |
| Teacher-forced character accuracy | 59.0036% | 61.5760% | 64.9300% |
| Negative log likelihood | 1.343088 | 1.263648 | 1.199827 |

The higher raw character accuracy did **not** produce better complete replies.
The highest observed validation complete count over all trained checkpoints was
22 for 2047 and 23 for 2048, including checkpoints with all five canonical
replies. Both stayed below the initial 25. Therefore both selected their
initial checkpoint, rather than promoting a worse model. Full failed training
state, optimizer and RNG checkpoints remain only on SSH Linux; no PT files are
included in these receipts or the product package.

The TRAIN/199-validation ranking froze at
`2026-10-14T05:37:36.492596+00:00`, with seed 2047 first by the predeclared seed
tie-break. Exact final weights were then bound to complete actual SAV area,
core/compiler hashes and equivalence evidence **before** final selection and
any heldout metrics were opened. No test-based switching occurred.

| Area-qualified circuit | Automatic complete SAV components | Clocks/output character |
|---|---:|---:|
| 2047 minimum | 8,858 | 878 |
| 2047 faster | 9,401 | 498 |
| 2048 minimum | 8,861 | 878 |

Final heldout results for the selected 2047 initializer exactly matched the
accepted baseline and 2048 initializer: original test **18/234 complete,
1957/3514 characters (55.6915%)**; legacy **3/5 complete**; new teacher holdout
**0/21 complete, 69/329 characters (20.9726%)**. There is no measured model
capability improvement and no regression. Circuit size/speed improvements are
reported separately from unchanged neural quality.

Both source maps matched over all 17 protected source/data files, including
original accepted weights, corpus, trainer and independent proofs. Both worker
start/end receipts and the host launcher verified memory.max=17,179,869,184 and
memory.swap.max=0; actual leaf swap.current=0. Every leaf and shared-parent
memory event counter had zero increment during this round, including OOM and
OOM kills. Both authorized V100 compute queues were empty after training.
Lifetime peaks in raw cgroup receipts include prior runs and teacher loading;
they are not isolated round-two peaks.

The immutable generic evaluator retains its historical
`final_actual_sav_area_and_equivalence_still_required=true` field because that
helper does not read area manifests. `evaluation/final-acceptance.json` records
that this round's launcher completed the actual area gate before invoking it;
the raw evaluator source/report remain intact.

`training/` contains raw histories, timers, PID/GPU/cgroup/source receipts,
ranking and selected JSON weights. `evaluation/` contains final area audit,
selection, heldout results and final acceptance. `workflow/` preserves frozen
source/data paths. Top-level CPU/V100 proof receipts and the root-reviewed area
manifest are copied verbatim; their paths retain original SSH provenance.
No functional test or training ran on the local workstation.

One future circuit proposal is caching the prompt's untruncated integer
`context @ Wc + Bh` projection once per reply. It was **not implemented in this
round**. Any future version must retain full accumulator precision, preserve
bank read/write dependencies and pass actual whole-SAV area and equivalence
checks; no size or speed result is claimed for it.
