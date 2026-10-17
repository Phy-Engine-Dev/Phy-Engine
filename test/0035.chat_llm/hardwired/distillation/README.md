# Offline teacher and sparse recurrent student

The teacher is the user's existing cached `shawnw3i/Qwen3.8-27B-AWQ-MTP`, served
locally as `qwen38-27b`. No remote model downloads or paid API calls are used.
The latest user constraint is a shared **16 GiB `memory.max`, zero-swap cgroup**
on SSH Linux. Teacher inference and CUDA student training run in separate phases
inside this root-provided parent. The teacher is released before student jobs
start. Final SAV inference has no teacher or host-model dependency. Historical
64 GiB diagnostic records remain intact and do not describe the new run.

`teacher-launch.json` records the reviewed cached-image launch, local
snapshot IDs and earlier startup failures. Root updates its current resource
configuration to the new 16 GiB parent before launching. `teacher_runtime.py` runs on the
SSH Linux host and provides `start`, `status` and `stop`. It never replaces an
existing container; its ownership label limits stop operations to this task's
service. Startup pins the already installed image ID. The teacher uses the
same shared 16 GiB host-memory limit and zero swap, a loopback-only API, 2048 context
tokens, one sequence and 512 MiB KV cache per GPU. In the installed image,
Mamba's aligned block was 784 tokens, so the batch-token budget is 1024.
These settings still require an actual generation test after startup.

```sh
python3 test/0035.chat_llm/hardwired/distillation/teacher_runtime.py status \
  --output results/chat-gpu-training-20261014/distillation-20261014/teacher-runtime/status.json
python3 test/0035.chat_llm/hardwired/distillation/teacher_runtime.py start \
  --output results/chat-gpu-training-20261014/distillation-20261014/teacher-runtime/start.json
```

If status finds a container created by an earlier attempt, inspect its log and
state before launching another service. The previous failed diagnostic
containers remain available; no user-owned `vllm` service is replaced. Host
cgroup memory limits, peak and events are saved when accessible; GPU memory
and compute processes must also be recorded before unloading the teacher and
starting students. The explicit KV limit controls cache allocation separately
from model weights, as described in the
[vLLM engine arguments](https://docs.vllm.ai/en/v0.11.0/configuration/engine_args.html).

Finish the existing native area job before loading the teacher. The runtime
records host available memory and active `verilog2plsav` processes, and defers
teacher startup while a native synthesis job is active. The shared 16 GiB parent
bounds the combined memory use of its descendants; separate historical cgroups
did not provide this aggregate bound. The earlier connectivity
failure has not been diagnosed; this scheduling rule does not claim its cause.

`generate_teacher_data.py` uses two bounded stages. The first creates new
question paraphrases using known TRAIN topic examples and canonical answers.
These rows are explicitly marked **augmentation**. The second asks the cached
teacher to answer those new questions without supplying the canonical or
expected answers. Its actual responses become the student hard labels. Raw
requests, raw responses, token usage, rejection counts, hashes, and both data
sources are preserved separately. This is hard-answer distillation; no teacher
probability distribution or KL objective is claimed.

About one fifth of the new true-teacher questions are reserved by the fixed
rule `SHA256(normalized question) modulo 5 == 0`. They are saved in
`teacher-holdout.tsv` and never enter training or checkpoint selection. The
remaining rows are written to `teacher-train.tsv`. Final reports separately
measure the original test sets and this additional teacher holdout. Exact
prompt collisions with the original corpus are blocked. Literal differences
between true teacher answers and canonical augmentation labels are recorded,
since valid paraphrases need not have identical text. Explicit yes/no reversals
are rejected; semantic quality is reviewed before student training. The
original corpus rows and targets are kept unchanged.

The default bound is 128 questions: at most sixteen paraphrase requests and
sixteen answer requests, with eight samples per call and 1024 output tokens per
call. Each paraphrase request covers two TRAIN topics. All 199 validation, 234
independent-test, and five legacy-test prompts are excluded before an API request
can enter student training. Questions are at most 48 characters; true teacher
answers are at most 32. Only lowercase English letters and spaces are accepted.

`test_teacher_filter.py` runs a fixture HTTP server to verify held-out blocking,
duplicate rejection, alphabet and length checks, and the absence of expected
answers in the second-stage request. Fixture outputs are not actual teacher
data and are clearly labelled.

Both hardware students use H24, signed 3-bit Q2 learned coefficients, 7-bit Q6
hidden values, four recurrent incoming edges, and eight incoming edges per
output neuron. Seed 2045 has a fixed identity diagonal, integer value `4`.
Seed 2046 has a fixed `0.75` diagonal, integer value `3`. Each neuron has three
learned off-diagonal edges.
The topology is sparse from initialization. It does not prune the hidden
representation of a previously dense network. The fixed diagonal uses a
hardwired shift; it is not a learned coefficient or a ROM word.

Weights JSON stores the **actual** Wh matrix, including the fixed diagonal.
This lets the ordinary integer reference perform the correct operation.
`fixed_residual_diagonal` identifies the nonlearned diagonal, and all learned
coefficients remain in `[-4, 3]`. `weight_bits` and `learned_weight_bits` are three;
`effective_weight_bits` is four for diagonal `4` and three for diagonal `3`.
All arithmetic bounds and verification use the actual integer coefficients.
**Legacy weight-ROM export is prohibited** for this format. A signed three-bit
ROM would misinterpret positive `4`. Use the hardwired compiler; its optional
compatibility `weights.v` is an empty unused stub, not a ROM containing model
weights. The format declares `requires_hardwired_export=true` and
`legacy_weight_rom_export_compatible=false`.

`../model_contract.py` checks matrix dimensions, integer types, learned and
effective ranges, declared scales, decoder semantics and the actual residual
diagonal before compilation. Booleans and floating-point coefficients are
rejected. `../verification/test_model_contract.py` covers positive residual
`4`, position constant `256`, width truncation and malformed tensor metadata.
The position operand and accumulator widths follow actual integer bounds.

`train_distilled_tiny.py` performs 1800 seconds of synchronized optimizer work
per candidate, excluding evaluation and idle time. Two V100 candidates use seeds
2045 and 2046 after actual hardware area screening. It preserves the original
1583 TRAIN rows and their targets, adds true teacher rows, and leaves all held-out
targets unchanged. Short-question curriculum, quantization-aware training,
scheduled sampling, a training-only prompt auxiliary head, and a decreasing
AdamW learning rate are used. The predefined recipes are:

| Seed | Fixed Q2 diagonal | Teacher repeat | Canonical TRAIN repeat | EOS loss weight |
| --- | --- | --- | --- | --- |
| 2045 | 4 / 4 = 1 | 2 | 50 | 1.5 |
| 2046 | 3 / 4 = 0.75 | 1 | 80 | 2 |

These differences are chosen before training and only validation ranks their
results. No claim is made that the lower diagonal will perform better. The
activation's forward value is exactly clipped
Q6; a softsign surrogate supplies gradients outside saturated ranges. The
auxiliary head is discarded during export.

Only canonical TRAIN eligibility and the fixed 199-example validation set rank
checkpoints. Independent and legacy tests are evaluated after selection. Full
state, optimizer state, random-generator state and actual optimizer time are
saved for bounded interruption recovery. Resuming uses the remaining budget and
preserves earlier best validation checkpoints; it does not restart the timer.

The synthetic routed H24 circuit measured 9301 complete automatic-clock SAV
components. That is an area feasibility check, not the final count of trained
weights. Final learned coefficients, actual SAV count, integer/RTL equivalence,
physical-byte wiring, scrolling and full SAV replay must all pass before a
student can replace the accepted model. The `9301` probe specifically used
diagonal `4`; it is not proof that trained diagonal `3` or `4` will meet the limit.

`run_linux_pipeline.py` is the single Linux-only entry point. Each stage requires
a fresh output directory and an exclusive lock. `--required-cgroup-parent` must
name the root-provided shared 16 GiB, zero-swap cgroup. The entry point verifies
both container limits and membership in this parent, records GPU UUIDs, checks that no other V100 compute process is
active before CUDA training, and preserves source/data/baseline hashes. The
teacher stage uses an existing root-managed container and never creates or
starts a teacher service. It also does not create or start the framework. Root
must supply its running task-owned container name explicitly; the container must
have label `phy-engine.task=chat-distillation`. Docker and Podman framework engines
are supported. Teacher release is required before either CUDA stage. Student and
old-budget finisher processes independently reject limits other than 16 GiB and
zero swap, and record their actual process cgroup before and after training.
Each worker also holds a shared per-V100 file lock for its whole lifetime. This
prevents duplicate optimization even if an outside launcher is terminated.
Identity records include the container PID, boot ID, process start time and full
command line. A caught launcher interruption sends SIGTERM for checkpointing,
confirms exit, and uses SIGKILL only if the owned worker fails to exit in time.
Cleanup retains the pipeline lock until exit is confirmed; prior logs and atomic
checkpoints remain available for bounded resumption.

The student stage runs both seeds concurrently for **1800 actual optimizer
seconds each**. Teacher startup, forward proofs, validation and final held-out
evaluation do not count toward that timer. All held-out evaluation is deferred
until a cross-seed validation selection manifest freezes the choice. It then
compares both candidates and the accepted baseline on the original independent
and legacy tests and on the new teacher holdout. Equal scores are not reported
as model improvement; regressions are explicitly listed, and held-out results
never trigger selecting the other seed.

Example commands on SSH Linux, after root verifies service/GPU availability:

```sh
python3 test/0035.chat_llm/hardwired/distillation/run_linux_pipeline.py \
  --stage teacher --teacher-container ROOT_PROVIDED_CONTAINER \
  --required-cgroup-parent /sys/fs/cgroup/ROOT_PROVIDED_PARENT \
  --output results/chat-gpu-training-20261014/distillation-20261014/teacher-run-UNIQUE

python3 test/0035.chat_llm/hardwired/distillation/run_linux_pipeline.py \
  --stage students \
  --framework-container ROOT_PROVIDED_16G_FRAMEWORK --framework-engine docker \
  --required-cgroup-parent /sys/fs/cgroup/ROOT_PROVIDED_PARENT \
  --teacher-data results/chat-gpu-training-20261014/distillation-20261014/teacher-run-UNIQUE/teacher-data \
  --output results/chat-gpu-training-20261014/distillation-20261014/student-run-UNIQUE
```

The optional `--stage finish-old` only completes the earlier interrupted
experiments' confirmed remaining budgets. It does not add another thirty-minute
run. Use `--resume-2045` or `--resume-2046` with the earlier `latest.pt` and a new
output directory if a student phase is interrupted. Atomic, self-contained
checkpoints preserve the earlier best model, optimizer state, RNG state, data
hashes, recipes and the remaining optimizer budget.

The completed 2026-10-14 run used the new shared 16 GiB parent. Each seed trained
for 1800 actual optimizer seconds. The frozen choice, seed 2046, completed
12/234 original test replies at 46.04% teacher-forced character accuracy, below
the accepted baseline's 18/234 and 55.69%; legacy completion fell from 3/5 to 0/5.
It failed canonical product eligibility. Neither new student replaces the
accepted model. Both had 0/21 complete replies on the new teacher holdout,
although their teacher-forced character scores were higher there. Full timing,
teacher review, frozen selection, negative results and resource evidence are in
[`TRAINING-REPORT.md`](receipts/20261014-16g/TRAINING-REPORT.md).
