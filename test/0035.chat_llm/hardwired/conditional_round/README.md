# Conditional continuation round

This isolated round preserves the accepted H16 conditional neural network and its
independent prompt-context matrix Wc. It initializes all seven learned tensors
from accepted weights SHA256
`081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc`.
Seed 2047 uses int5/Q4 and one copy of reviewed teacher training data. Seed 2048
uses int6/Q5 and two copies: every initial integer coefficient and its scale are
exactly doubled, so initial Q6 hidden states and natural greedy replies match
the accepted model. No topology change, pruning, fixed diagonal, response table,
runtime teacher, or legacy ROM exporter is used.

Both students run in parallel on the two V100 GPUs for 1,800 actual synchronized
optimizer seconds each. Setup, evaluation, checkpoint I/O and teacher work do
not count toward that budget. Each uses canonical training repeat 100, EOS loss
weight 1.5, auxiliary training-only loss 0.05, learning rates 0.0006/0.0003/0.00015
at 0/1,080/1,530 seconds, direct hardclip and Q6 straight-through rounding.
Scheduled sampling begins after 300 optimizer seconds and ramps to 0.10 after
900 seconds; every fourth batch stays fully teacher-forced. Initial weights
remain a valid best checkpoint at optimizer second zero. Resume restores the
model, AdamW, CPU/CUDA RNG, confirmed optimizer timer and best checkpoint.

The teacher dataset contains 83 reviewed training pairs and 21 hash-held pairs;
all original 1,583/199/234/5 splits and targets stay fixed. Selection uses only
canonical TRAIN eligibility and 199 original validation replies, then validation
negative log likelihood. The 234 original test, 5 legacy and 21 teacher holdout
metrics remain sealed during training and ranking. Teacher-forced character
accuracy retains the existing 30-logit metric, while greedy hardware generation
uses only the 28 permitted character/EOS tokens and requires natural EOS.

`run_linux_round.py` has three stages, each requiring a fresh output directory:

- `proof`: independent integer/FP32 forward proof, CPU by default. A CUDA proof
  requires the root task's scheduled GPU window.
- `train`: validates the proof's source hashes, starts both students under the
  shared 16 GiB no-swap parent, and writes `validation-ranking.json`. It never
  opens heldout metrics.
- `evaluate`: requires `--training-run` and `--area-manifest`, validates frozen
  source/data and actual artifact hashes, selects the highest validation-ranked
  candidate with all five canonical replies and complete equivalent SAV at
  most 10,000 components, freezes that choice, then opens heldout metrics.

Common Linux launcher arguments are `--framework-engine podman`,
`--framework-container phy-engine-chat-train-v100-16g-20261014`,
`--container-python python3`, `--required-cgroup-parent` (the root-provided shared
16 GiB parent), `--teacher-data` (reviewed teacher directory) and `--output`.
Training additionally takes `--proof-receipt` and optional `--resume-2047` /
`--resume-2048`; training must wait for root's GPU-free authorization.

The root-produced area manifest has `candidates`, each containing `seed`,
`weights_sha256` and `variants`. Each variant records `whole_sav_components`,
`equivalence_passed: true`, plus path/SHA256 pairs for `sav`, `core`, `binary`
and `equivalence_report`. Paths can be absolute or relative to the manifest.
Both candidates must have entries; a rejected candidate can have no variants.
The manifest must describe final learned weights and the complete terminal,
including input, displays, history and automatic clock. Initial-weight area
probes cannot establish final area eligibility. No candidate switching based
on heldout results and no automatic model promotion occur.

The launcher holds a global pipeline lock and each worker holds its GPU UUID
lock. PID receipts bind boot ID, process start ticks and exact command line;
cleanup cannot kill an unrelated process. Source hashes include all new Python
files, proof/referrer modules, accepted weights and original/teacher data.
Kernel memory/swap limits and usage/events are recorded at start and end.
All functional execution is restricted to the root-owned SSH Linux framework;
the local workstation is used only for source editing and receipt copies.
