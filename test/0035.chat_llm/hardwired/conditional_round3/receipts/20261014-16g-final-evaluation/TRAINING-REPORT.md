# Sequence-focused conditional continuation

This isolated round addresses the previous round's validation regression:
character accuracy rose from 59.00% to 61.58% / 64.93%, while complete replies
fell from 25/199 to 13/199 / 22/199. Those are original TRAIN/validation findings;
heldout metrics do not define this recipe. Old round sources and receipts remain
frozen. This round completed on SSH Linux after the host restart, inside the
shared 16 GiB / zero-swap parent. All four fresh CPU/V100 forward and
objective/gradient proofs passed before training.

| Student | Actual optimizer seconds | Updates | Raw final canonical / validation complete replies | Selected checkpoint |
|---|---:|---:|---|---|
| 2049, output only | 1800.001294212 | 1,300,577 | 4/5 / 18/199 | Initial, 5/5 / 25/199 |
| 2050, bounded all-tensor | 1800.000953130 | 160,873 | 2/5 / 7/199 | Initial, 5/5 / 25/199 |

The output-only student's final teacher-forced validation character accuracy
rose from 59.0036% to 59.4920%, while its complete replies fell from 25 to 18.
The all-tensor student ended at 47.7043% character accuracy and 7 complete
replies. Neither improved complete generation; both retained checkpoint zero.
No neural model has been promoted. The TRAIN/validation ranking froze at
2026-10-14 08:00:19.751690 UTC. After the final area gate passed, selection froze
at 08:08:55.598995 UTC, before heldout inference. The selected seed 2049, seed
2050 and accepted baseline all obtained the same independent results: 18/234
complete replies and 1957/3514 characters (55.6915%), legacy 3/5 complete,
teacher 0/21 complete and 69/329 characters (20.9726%). Equality is not a measured
model improvement. No result changed the frozen choice.

The final hardware gate binds logical Q5 weights to the original physical Q4
weights by exact rescaling of all 1,614 coefficients. The manual full SAV has
9,865 components and a complete 36,525-phase native proof. The automatic SAV
has 9,867 components; its evidence combines complete graph checks with the
native bridge, rather than a full automatic-SAV analog simulation. Input
encoding takes 178 cycles per token; output takes 498 cycles for the cold first
token and 426 cycles for subsequent tokens. These circuit results preserve the
model's mathematics.

The shared parent's measured peak was 3,479,547,904 bytes and the framework leaf's
peak was 3,058,774,016 bytes. Kernel limits were 17,179,869,184 bytes / swap zero,
all memory events remained zero, final actual swap was zero, and both V100
compute contexts exited. All 22 protected source/data hashes matched before and
after training. Small receipts and frozen workflow files are in
[receipts/20261014-16g](receipts/20261014-16g/), with a separate immutable
[final-evaluation receipt](receipts/20261014-16g-final-evaluation/); checkpoints
remain on SSH only.
`sequence-round3-run-001` preserves an initial proof-path precheck failure with
zero optimizer steps; the successful run is `sequence-round3-run-002`.

Both predefined students use the accepted H16 conditional model, restore all
seven tensors including independent Wc, and promote int5/Q4 to int6/Q5 by
doubling every integer coefficient and its scale. Initial Q6 hidden states and
natural replies therefore match the accepted model. Its immutable SHA256 is
`081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc`.

| Recipe | Seed 2049: output only | Seed 2050: bounded all-tensor |
|---|---|---|
| Trainable tensors | Wo, Bo (510 coefficients) | All seven (1,614 coefficients) |
| Frozen tensors | Wx, Wh, Bh, Wp, Wc | None |
| Activation forward | Exact clipped Q6 | Exact clipped Q6 |
| Activation backward | True hardclip + rounding STE | Identity STE through clip + rounding |
| Parameter range | Signed int6 bounds | Initial Q5 integer ±1, intersected with signed int6 bounds |
| Keeping existing behavior | KL 0.05 on initially naturally correct original TRAIN sequences | Mean matrix-normalized squared displacement in Q5 units, weight 0.001 |
| Teacher / auxiliary / scheduled sampling | None | None |

Each candidate runs on one V100 concurrently for exactly 1,800 synchronized
optimizer seconds; setup, cache inference, validation and checkpoint I/O are
excluded. Both use learning rates 0.0001 / 0.00005 / 0.00002 at actual seconds
0 / 1,080 / 1,530, batch size 192, gradient norm cap 1.0 and EOS weight 1.0.
Only the five canonical training prompts are repeated 100 times, giving 2,078
training rows from the original 1,583. No teacher row, validation input or
heldout input enters the loss or curriculum.

The loss combines sequence-equal character cross entropy and a first-error
hinge of weight 0.2 and margin 0.1. Each sequence CE is divided by its own valid
reply token count, including EOS, before averaging. Legal natural output IDs
are **0..26 and EOS28**; SEP27 and BOS29 are excluded from first-error decisions
and KL. Hinge locally maps EOS28 to index27 of the 28 legal scores.

The first legal teacher-forced mismatch is also the natural greedy first
divergence: before that mismatch, every generated previous token equals its
target, and this decoder depends only on fixed prompt context, previous token
and reply position. This identifies early EOS and failure to emit target EOS
without training continuation after a generated EOS. The stopped-gradient
original TRAIN cache refreshes every 60 optimizer seconds. Completely correct
sequences have zero first-error loss. No validation result changes curriculum
weights. Independent proof must cover this prefix argument and adversarial high
SEP/BOS scores, early EOS, late EOS and correct EOS.

Output-only training precaches exact Q6 decoder features because its five input
and context matrices remain frozen. Batch training and first-error refresh then
compute only Wo/Bo. Cached features must prove equal to full forward inference
for different output weights; this increases real optimizer throughput without
changing the model or the loss. The all-tensor student recomputes its encoder and
decoder normally. No extra hardware tensor, hidden bank, response table, runtime
teacher or inference classifier is introduced.

The all-tensor trust region is specifically **one Q5 integer unit = 1/32**
around the doubled initial coefficient, rather than one old Q4 unit. Projection
occurs after every optimizer update. Clip forward remains literal and exact;
the identity derivative changes training only. Full-encoder gradient proof on
reachable initial/trust-region weights must pass. Gradient norms are accumulated
in float64 to prevent float32 squared-norm overflow; nonfinite loss or gradients
abort before optimizer update and preserve a failed report/checkpoint.

Resume restores model, optimizer, CPU/CUDA RNG, actual timer, best checkpoint,
first-error cache and the next refresh threshold. Checkpoints bind the trainer,
all seven imported dependency files and Torch/CUDA versions; dependency or
runtime changes reject a resume. The initial checkpoint at
actual second zero remains eligible. Model ranking uses only five canonical
TRAIN replies and the unchanged 199-example validation set, then validation
negative log likelihood. Final learned complete SAV area and exact artifact
hashes must be verified before selection freezes and any 234-test, 5-legacy or
21-teacher holdout metrics open. No test-based switching or automatic model
promotion occurs.

The root-owned Linux launcher and resource guard require the existing shared
16 GiB memory.max / zero-swap parent and task-owned framework, enforce GPU/PID
locks and bind fresh CPU/GPU forward plus objective/gradient proofs to source
hashes. All four receipts are required: CPU forward, CPU objective/gradient,
V100 forward and V100 objective/gradient. Their complete dependency hashes,
Torch/CUDA versions and GPU identities must match the training runtime.
Interrupted launches retain the pipeline lock until every registered worker
has a confirmed exit, even if writing cleanup diagnostics fails.
Training must wait for the root task's final proof and GPU-free GO. The
local workstation is used only for source edits and receipt copies; no local
functional test or training is permitted.
