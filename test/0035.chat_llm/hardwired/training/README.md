# Hardwired neural model training

`continue_tiny_torch.py` runs two reproducible PyTorch experiments on the SSH
Linux V100 GPUs. Both start from the accepted 16-unit, signed 5-bit Q4 neural
weights, including the independently learned `wc` context matrix. The accepted
model files are not overwritten by training.

The dense experiment continues the same architecture. The sparse experiment
keeps four incoming connections per destination in `wh`, `wc`, and `wo`. Their
indices are fixed from the absolute accepted weights, with stable index ordering
for ties. A 300-second gradual pruning phase is followed by hard-mask training.
Hard-mask checkpoints retain the ordinary dense JSON dimensions, so the
hardware compiler can directly consume and specialize the zero entries. There
are at most 870 nonzero learned coefficients across all exported matrices and
biases; zero coefficients can reduce that count further.

Both experiments preserve the original 1583 training, 199 validation, 234
independent test, and 5 legacy test splits. No independent or legacy example is
used for training or checkpoint selection. The twelve training demonstrations
have a 20-fold sample weight, reduced from the prior repair's 200-fold weight.
The training-only semantic auxiliary head supervises the prompt encoder and is
discarded before export. Inference consists only of integer neural operations;
there is no runtime category selector, stored answer table, or host inference.

The objective combines teacher-forced cross entropy, a 25% recovery objective
with one-step model-predicted predecessor tokens, and an auxiliary encoder
classification loss. Recovery sampling increases to 30%. This is a one-step
on-policy perturbation objective, not full autoregressive rollout training.

Each run performs 1800 seconds of actual synchronized optimizer work. The timer
excludes evaluation and idle time. CUDA matrix multiplication uses float32, with
TF32 disabled; 5-bit weight and 7-bit hidden quantization use straight-through
rounding. Signed integer rounding is `floor(value * scale + 0.5)`, matching the
existing hardware reference. AdamW, gradient clipping, and a decreasing
learning-rate schedule are used.

Reports record the actual optimizer time, step count, selected checkpoint time,
seed, GPU UUID, framework version, source and corpus hashes, validation history,
and the final untouched independent tests. GPU telemetry is sampled every five
seconds. Results remain diagnostic until the final integer/RTL/SAV validation
and the complete PhysicsLab component count pass.

The first sparse conditional experiment was stopped after 840.0924 confirmed
optimizer seconds because it lost generation quality. Its logs and checkpoint
remain diagnostic. `repair_recurrent_torch.py` spends the remaining 959.9076
seconds on a plain recurrent H16 model, with Wh fan-in four and Wo fan-in eight.
It removes Wctx and positional weights and has at most 830 nonzero coefficients.
The source is the previously trained plain H16 Q3 checkpoint, dequantized and
requantized to 5-bit Q4. The failed conditional experiment is part of the GPU1
experiment budget, **not** part of the recurrent model's training ancestry.
The report distinguishes the earlier plain model's 1800 training seconds, the
current recurrent continuation seconds, and the total GPU1 experiment budget.
Unlogged time between the final diagnostic entry and stopping the failed job
is excluded, making the cumulative budget a conservative verified lower bound.

The recurrent repair uses ordinary recurrent hidden-state updates for both
encoding and generation. A training-only auxiliary head observes the prompt
state at SEP. Three quarters of batches progressively sample model-predicted
predecessor tokens, while one quarter remains teacher forced. Checkpoint ranking
uses canonical TRAIN complete replies and validation complete replies, with
independent tests deferred to the end of training.

Example commands inside the dedicated training container:

```sh
python /task/hardwired/training/continue_tiny_torch.py \
  --initial /task/model/weights.json --device 0 --seconds 1800 \
  --seed 2041 --output /results/hardwired-20261013/dense-continuation

python /task/hardwired/training/continue_tiny_torch.py \
  --initial /task/model/weights.json --device 1 --seconds 1800 \
  --seed 2042 --fan-in 4 --output /results/hardwired-20261013/sparse4
```
