# Fixed-weight neural chat experiments

The accepted byte-chat release remains in `../model/` and the immutable
`/tmp/phy-engine-chat-byte-product-20261013` package. These experiments are
isolated until a trained model passes the component budget, quality checks,
integer/RTL comparison and actual saved-circuit replay.

`generate_hardwired.py` compiles weights into constant shift/add dot products.
`generate_lane_core.py` routes fixed products into shared arithmetic lanes.
`generate_micro_core.py` expands coefficients into signed power-of-two terms
and reuses one add/subtract chain. The routing variant factors source selection
and shift controls. These are specialized circuits with shared arithmetic;
they are not fully spatial neural arrays. No runtime weight coefficient bus,
general multiplier or external neural service is required by the final SAV.
The token embedding selection and static connection controls become gates.

`generate_routed_lane_core.py` specializes plain recurrent int3 models into
shared identity, double, triple and quadruple operators. Each lane selects a
hidden source and one of those fixed operators through compiled wiring. It
supports non-power-of-two hidden sizes and uses separate recurrence/output
chunk counts, avoiding output fan-in padding during recurrence.

`generate_fast_output_core.py` is a further isolated variant. The
first output chunk starts from its constant bias and the last chunk compares
the completed score directly, eliminating OUT_BIAS and OUT_CHECK clocks. It
keeps the same strict greater-than argmax tie rule, output backpressure,
reset/clear and maximum reply cap. For the H24 two-lane synthetic topology,
the subsequent token schedule is 210 clocks instead of 266. Linux whole-SAV
area measurements appear below; final trained integer/RTL/SAV replay is still
required before release.

Its optional `--row-chunks` ends each row after its last nonzero edge chunk;
empty rows retain one zero chunk. Optional `--factor-embedding` separates the
narrow signed Wx and Bh lookups before a shared coefficient addition and
the Q6 shift. It preserves embedding zero for invalid token30/31 or neuron
addresses. Both options are disabled by default and require their own frozen
source, integer proof and complete SAV area comparison. Savings are not assumed.

`generate_residual_micro_core.py` is an isolated plain-recurrent candidate.
For a fixed identity diagonal it computes embedding plus the diagonal hidden
shift through the shared INIT carry chain, then routes only off-diagonal
microterms. It keeps the full actual Wh matrix and its original conservative
prefix bounds. Rows with no off-diagonal terms retain a zero MAC clock. This
can remove up to one MAC clock per neuron, but the INIT input-selection gates
have an area cost. It has not been synthesized or functionally tested yet;
use the independent folded-INIT proof before any area or release decision.

`generate_fast_micro_core.py` fuses the same output operations into the routed
micro carry chain. It saves 56 output clocks and supports factored embedding
and the identity-diagonal INIT fold as separate options. The separate
`verification/verify_fast_micro.py` checks real clock edges against direct
integer prefixes, first-term bias, final-term argmax, strict ties, 28 visible
logits, backpressure, reset and output deadlines. The three frozen H24 probe
variants passed this RTL proof in the Linux 16 GiB/no-swap container. Their
complete SAV replay remains a final acceptance requirement.

All numbers below include the byte terminal, controls and automatic clock.
They are development measurements, not model-quality acceptance:

| Architecture / frozen probe | Complete elements | Subsequent token interval |
|---|---:|---:|
| Accepted H16 int5 serial coefficient/MAC design | 9051 | 906 cycles |
| Same accepted weights, final-MAC argmax fusion | 9041 | 878 cycles |
| Same accepted weights, constant BO/final-MAC fusion | 9252 | 850 cycles |
| Same accepted weights, exact shared bitplane ROM (current default) | 8858 | 878 cycles |
| Same accepted weights, paired ROM and two signed products | 9370 | 526 cycles |
| Same accepted weights, paired ROM/products and static BO | 9401 | 498 cycles |
| H16 sparse4 direct dot products | 20807 | 46 cycles |
| H16 sparse4 shared fixed products, 4 lanes | 12860 | 166 cycles |
| H16 sparse4 shared fixed products, 1 lane | 12612 | 362 cycles |
| H16 conditional sparse4 static CSD microterms | 10949 | 432 cycles |
| H16 recurrent Wh4/Wo8 static CSD microterms | 10049 | 522 cycles |
| H24 int3 residual Wh4/Wo8 static microterms | 11135 | 512 cycles |
| H24 int3 residual Wh4/Wo8 factored routing | 9301 | 512 cycles |
| H32 int3 residual Wh4/Wo8 factored routing | 10256 | 568 cycles |
| H24 shared operators, 2 lanes, fused output | 9470 | 210 cycles |
| H24 shared operators, 2 lanes, fused/factored embedding | 9290 | 210 cycles |
| H24 shared operators, 3 lanes, fused/factored embedding | 9767 | 182 cycles |
| H24 routed micro, fused output | 9275 | 456 cycles |
| H24 routed micro, fused/factored embedding | 9118 | 456 cycles |
| H24 routed micro, fused/factored embedding/identity INIT | 9220 | 432 cycles |
| H24 shared operators, 4 lanes, fused/factored embedding | 10165 | 130 cycles; exceeds limit |

The H24 probe provides a plausible budget for a larger sparse student. Its
learned coefficients are signed int3 Q2. The recurrent diagonal is a fixed
identity coefficient **4**, which is not learned and lies outside the learned
signed three-bit range. `weights.json` stores the actual effective matrix and
marks `fixed_residual_diagonal=4`; the compiler makes that diagonal a wire shift.
Use the fixed-weight generator rather than exporting it through a three-bit
coefficient ROM. Every final trained checkpoint needs a fresh whole-SAV count;
the 9301-element synthetic probe does not establish its final area or accuracy.

`generate_serial_fused_core.py` provides two isolated derivatives of the
accepted dense H16 model. The default compares the signed completed score in
the final output MAC edge while retaining the one-port ROM's bias clock. It
removes 28 clocks per output token and 10 actual components. Optional
`--fuse-output-bias` adds a separate fixed BO lookup and starts the first MAC
from that bias, saving another 28 clocks at a cost of 211 components versus
the default derivative. These earlier probes preserved the archived source;
each derivative retains identical coefficient values and protocol fixtures.

Both passed the four existing RTL suites and actual complete manual-SAV replay.
The default covered 71157 sampled phases and 996184 known control-bit checks;
the corrected BO variant covered 69309 phases and 970312 control-bit checks.
Each checked all nine physical 256-bit byte-screen snapshots and preserved
the exact learned output stream and scrolling. Both also passed independent
serial arithmetic, protocol and clock-edge acceptance: all 2048 ROM addresses,
all signed int5/Q6 product operands, 1920 previous-token/position combinations,
44 aborts, six forced-cap/tie generations and complete signed-prefix observers.
The BO lookup additionally checked all 32 valid/padded selector values. The BO
variant's first generator attempt failed the model RTL test because a replaced
standalone `else` needed explicit grouping; its raw failure and ineligible
marker are preserved remotely. Only the corrected `-v2` directory is usable.

The 9041-element/878-clock core was the preceding test default.
Its archived 906-clock source remains at `archives/accepted-20261013/chat_lm.v`,
and the immutable 2026-10-13 release remains unchanged. The fresh verified
bundle was `/tmp/phy-engine-chat-byte-product-16g-20261014`, including the
9252-element/850-clock alternate and a standalone Linux embedded-Yosys compiler.
Export and saved-replay receipts are in `debug/receipts/accepted-serial-*`.
The accepted JSON has 244 nonzero Wh, 237 Wc and 472 Wo coefficients. A
read-only routed-CSD estimate predicts 1217 clocks even after output fusion,
so that dense hardwire branch was stopped before synthesis; see
`debug/receipts/accepted-conditional-csd-estimate-20261014.json`.

New exports explicitly separate `learned_weight_bits=3` and
`effective_weight_bits=4` for diagonal4. The earlier frozen probe predates this
contract; retain its JSON and source unchanged and create a metadata-correct
derivative for new compilation. A fixed diagonal3 with Q2 represents 0.75,
fits effective int3, and uses the existing shared triple operator. It is not
an identity residual and cannot use the diagonal4-only INIT shift fold.
All constants, prefix bounds and product widths derive from actual integers.

The independent verifier checks all 128 signed Q6 operand values, CSD signs and
prefix widths, carry-chain boundaries, all 30 previous tokens and 64 reply
positions, variable backpressure, clear/asynchronous reset and the 63-visible-
character plus EOS limit. Plain recurrent models have different first-token and
subsequent-token latency; `verification/measure_clock_budget.py` reports both.
The complete byte-terminal oracle and physical SAV replay remain required.

## Current exact ROM and paired-product release

The current repository default shares constant Boolean bitplane patterns in
the ROM and measures 8858 automatic / 8856 manual components at 878 clocks per
token. The previous flat ROM and 9041-element core are archived together under
`archives/accepted-20261014-9041`; the accepted JSON remains unchanged.

`debug/generate_paired_weight_rom.py` reads two adjacent original coefficients
from one 1024-pair address without copying the entire ROM. The two-product core
uses even indices 0,2,...14 and includes both signed products before clipping
or final argmax. The verified static-BO alternate measures 9401 automatic /
9399 manual components, 178 input clocks and 498 output clocks. Both published
variants passed independent ROM/signed-prefix/reset/backpressure/cap proofs,
global RTL and native SAV replay. `verification/verify_paired_serial.py` also
checks each lane separately and the original intermediate serial prefix.

Both latest conditional students completed 1800 synchronized optimizer seconds
in the shared 16 GiB/no-swap cgroup. Complete validation replies remained below
the initialization, so the best checkpoints retained all accepted integers
(with exact doubling for Q5). Actual area and full model equivalence froze
before opening holdouts. Independent test quality remains 18/234 complete
replies and 55.69% next-character accuracy; no new-model improvement is claimed.
See `conditional_round/receipts/20261014-16g/TRAINING-REPORT.md` and the fresh
`/tmp/phy-engine-chat-byte-product-round2-20261014` bundle. Its faster version
settles `hi` / `hello` / `bye` in 3700 / 7548 / 4872 Enter-to-ready clocks.

## Linux screening and final acceptance

The earlier two-lane client ended with a broken SSH connection before leaving
a candidate or export directory. Fresh 2026-10-14 screening ran sequentially
in the Linux 64 GiB/no-swap synthesis cgroup after the offline teacher stopped.
It measured five unique complete SAV variants and additional three/four-lane
variant without changing the accepted release. The two-lane fused variant
with row scheduling and factored embedding fits at 9290 components. Three
lanes fit at 9767 and reduce the token interval to 182; four lanes exceed the
limit by 165. Adding three-lane support changed only generator allowlists;
re-generating the existing two/four-lane cores verified byte-identical hashes.
The default and row-scheduled two-lane probe
cores are byte-identical because this synthetic topology has uniform fan-in.

Receipts are `debug/receipts/h24-whole-sav-screen-20261014.json` and
`debug/receipts/h24-lane3-whole-sav-screen-20261014.json` and
`debug/receipts/h24-lane4-whole-sav-screen-20261014.json`. Remote candidates,
raw SAVs, automatic SAVs and individual export logs are preserved under
`build-embedded/chat-fast-micro-20261014`. These are untrained area probes.
Their derivative metadata corrects the historical plain-decoder label and
effective precision, retaining the original weight SHA and every coefficient.
The area runner is `debug/screen_hardware_candidates.py`; its temporary export
limit allows retaining over-budget diagnostics, while every result separately
records the actual 10000-component decision. All model training runs inside
the distinct shared 16 GiB/no-swap cgroup.

The two new H24 students then completed 1800.014 seconds each. The frozen
validation-selected seed 2046 regressed from 18 to 12 exact replies on the
original 234-question test and failed canonical product eligibility, so its
weights were not promoted. Its actual trained four-lane export measured
10130 components and failed the budget; the two-lane export measured 9234
components and passed an independent integer/RTL proof with input 95,
first output 108 and subsequent-token interval 202 clocks. Three naturally
nonterminating trajectories hit the 63-visible-character/EOS deadline correctly.
These trained-model measurements are experimental, with no full physical SAV
replay. The promoted baseline-weight circuits have both complete native replays.

Each final trained checkpoint requires: model-contract validation; independent
integer/fixed-operator/FSM proof; measured first-token and subsequent-token
clocks; exact complete automatic-SAV count including the one byte input,
all 33 byte displays, terminal history, controls and clock; whole-terminal RTL
oracle; saved-circuit replay, reset/backpressure/scroll checks and physical
settling/runtime measurements. A shorter FSM schedule alone does not establish
faster physical execution. The screening exporter used a larger temporary
limit; acceptance always requires the actual complete count to be at most 10000.

## Offline teacher distillation

The teacher is the user's cached Qwen 27B AWQ snapshot, served by the existing
patched SM70 vLLM image on the two V100s. Load the local snapshot directories
directly: offline Hugging Face repository resolution also requires cosmetic
cache metadata which may be absent even when all weight shards are cached.

Teacher and student CUDA work run in separate phases:

1. A dedicated teacher service generates bounded training-only questions.
2. A separate teacher pass answers those new questions without receiving their
   expected answers. Raw requests, responses, token use and filtered pairs are
   retained. Forced-canonical paraphrases are labelled data augmentation.
3. Unload the teacher and verify that its GPU processes have exited.
4. Train sparse quantized student candidates on the saved teacher hard labels.

This is offline supervised sequence distillation. It does not claim teacher
probability/KL matching or a transfer of general Qwen capabilities. The original
199 validation, 234 independent test and 5 legacy-held-out prompts are excluded
from generated training data and retain their original targets. Checkpoint
selection uses training eligibility and validation; independent tests run only
after selection. Training-only auxiliary heads are discarded before export.

Resource settings reduce the teacher context to 2048, use one active sequence,
disable CUDA graphs and cap the KV cache explicitly. Mamba cache alignment in
the installed image chooses a 784-token block, so the prefill batch limit must
be at least 784; 512 causes a startup assertion. Use 1024 or 2048 and preserve
the original Flash-V100/TurboMind backend. The teacher still needs its model
weights in memory, but its large long-context cache and simultaneous student
allocation are avoided. Actual memory and runtime must be measured.

The student architecture, generated data and CUDA work remain experimental
until the final release records improved quality and **at most 10000 actual
components**. Earlier sparse/pruned trials did not improve the accepted model
and are retained as diagnostic evidence rather than promoted.

## Synthesis regression

Fixed-lane experiments exposed a Yosys `share -aggressive` crash when unsigned
zero-width operands were converted to signed supercell inputs. The vendor patch
checks emptiness before inspecting the final bit and appends a known zero sign
bit; otherwise an empty signed extension would become unknown. The permanent
`yosys_zero_width_share` CMake test covers three merged-operation cases and
393216 known output-byte comparisons. The isolated corrected compiler preserves
the accepted compiler and simulation-library snapshots. CPU and asynchronous
reset regressions are required before using it for a new release.
The patched-CLI CPU export regression passed; saved mapped-program logs also
record all twelve 8086 cases and the RISC-V self-check passing. The corrected
async-reset acceptance passed on 2026-10-14 in the Linux 64 GiB/no-swap test
cgroup: 12 strict SAV exports and 20 independent source-JSON/saved-circuit
comparisons, covering 5436 sampled phases at O1 through O4. Both fixture
process orders, both initial clock levels and the unchanged original RISC-V
passed. The baseline correctly rejected strict export and its lossy SAV
demonstrated a reset-state mismatch. The earlier time-zero path failure is
preserved remotely; changing the oracle filename from a 128-byte packed reg
to a SystemVerilog string resolved it. The receipt is
`test/embedded_yosys/receipts/async-string-regression-20261014.json`;
the compiler remained SHA256 `887de0dde42b7a2c28afc13ce23b6b0e24d8d9f72edf561ee97f942fbff6daf5`.
