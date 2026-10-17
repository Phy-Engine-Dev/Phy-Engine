# Physical-library optimization validation

The comparison target is the number of real PhysicsLab elements in a saved
circuit, including IO. Yosys cell count and imported PE model count are recorded
separately because a mux or enabled register can expand into several elements.
Changes preserve CPU RTL, ISA, all architectural registers and external cycle
timing. This mapping round leaves the digital event engine and asynchronous
reset helper unchanged. Their previously verified old-value sampling behavior
remains part of the frozen baseline.

The new immutable SSH Linux phase baseline is
`build-embedded/industrial-async-baseline-20261013`. Its manifest SHA256 is
`c855eb105e78055e41b34d0887159aaa860d12aca0df75711ffd0f8418e5752b`.
It freezes the previously accepted CLI, C-ABI library, all 16 profile SAVs,
13 program SAVs, source hashes, strict original exports and proof receipts.
The baseline CLI SHA256 is
`ed601581115da987c5c64f956e897eb31d65d7a3d71ecac33d4cfc1b9b8d0967`;
its library SHA256 is
`ee7897cbbcbd39bcae18f0b89bc3e11018ed1d317c03bcab01e911398c5deeed`.
The older `industrial-baseline-20261013` and earlier accepted receipts remain
unchanged.

| Circuit | Frozen O4 elements | Final candidate elements | Notes |
| --- | ---: | ---: | --- |
| Compact RV32I demo | 4806 | 4574 | Saves 232; ROM, one RAM word, UART and all 31 writable registers retained |
| Compact RV32I external core | 4591 | 4417 | Saves 174; external instruction/data byte interfaces retained |
| Real 8086-subset demo | 2411 | 2178 | Saves 233; standard subset encodings and internal ROM retained |
| Real 8086-subset external core | 2369 | 2146 | Saves 223; external instruction byte interface retained |
| Original full RISC-V example | 12206 | 12153 | Saves 53; strict lossless O4 export and unchanged RTL/ROM |

The adopted mappings share enabled/reset register controls and exact duplicate
gates, use the existing physical FF complementary output for guarded NOT(Q)
cones, and recognize additional Half/Full Subtractor functions. The linked
Yosys/ABC portfolio selects physical cost before wire count and maximum net
degree. Clock/reset/control cones, unknown models, analog nodes and multiple
drivers remain conservative barriers for FF-complement folding. No CPU
architecture, instruction latency or register count was changed.

Commercial synthesis techniques need a target-library interpretation:

| Technique | PhysicsLab suitability | Evidence required |
| --- | --- | --- |
| FSM extraction, reachable-state simplification, binary versus one-hot encoding | Useful: select by the resulting physical cost, including state decoding and register controls | Reset, legal/illegal opcode handling, exact clock counts and public outputs |
| Constant, duplicate and unused-register elimination | Useful when initialization, reset and all observable outputs permit it | Sequential equivalence, including enables and old-state reads |
| Register retiming | Possible with compatible registers and unchanged external latency; not enabled for this comparison | Sequential equivalence and every public output's cycle timing, with reset/enable/clock-edge contracts |
| Multi-bit flip-flop banking | Requires a real cell with independent data/state bits and a shared clock. The current D/JK cells are single-bit; Counter and Random Generator implement specific recurrences and cannot store arbitrary four-bit register data | A matching library cell and bit-by-bit truth/state proof; element grouping alone yields no count reduction |
| Clock-gating insertion | Requires a glitch-safe gating element and a valid clock contract. Prefer the existing enabled-register mappings during this round | Clock-edge and enable/reset priority proofs; no combinational gate on a clock without a suitable gating implementation |
| Physically aware sizing, buffering and placement | ASIC timing/congestion methods do not directly minimize this library's element count. PhysicsLab layout must still place every element and preserve connections | Actual saved element count, zero skipped placements, valid wire endpoints; no unsupported ASIC timing/power claims |
| Multi-output arithmetic/Boolean macro cuts | Useful when existing Full/Half Adder, subtractor or Multiplier functions replace more expensive gate cones | Exhaustive cut truth tables, output polarity/pin ordering, shared fanout preservation and saved-circuit CPU regression |

Cadence documents FSM/mux optimization and the tradeoff between state-register
count and decoding logic in [Under the Hood of Genus](https://community.cadence.com/cadence_blogs_8/b/breakfast-bytes/posts/under-the-hood-of-genus).
Its [sequential optimization overview](https://community.cadence.com/cadence_blogs_8/b/di/posts/addressing-sequential-elements-optimization-in-the-vlsi-chip-design)
describes unused, constant and merged-register controls. The
[Genus datasheet](https://www.cadence.com/ja_JP/home/resources/datasheets/genus-synthesis-solution-ds.html)
lists register retiming, physically aware multi-bit mapping and clock gating.

Synopsys explains retiming with unchanged output latency in its
[datapath QoR article](https://www.synopsys.com/articles/techniques-for-improving-qor.html).
[Design Compiler](https://www.synopsys.com/implementation-and-signoff/rtl-synthesis-test/design-compiler.html)
uses topographical timing/area prediction and physical guidance. These are
ASIC-library features; their published benefits are not measurements for this
PhysicsLab library. OpenROAD's
[flow variables](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/blob/master/docs/user/FlowVariables.md)
explicitly require a PDK containing multi-bit flops for clustering, and its
[placement documentation](https://github.com/The-OpenROAD-Project/OpenROAD/blob/master/src/gpl/README.md)
describes the clustering controls. The suitability judgments above are
inferences from these sources and the actual PhysicsLab pin/function mappings.

Read-only inventory checked PATH and common installation roots on both the SSH
host and the test cgroup. DC, Genus, standalone Yosys/ABC, OpenROAD/OpenSTA,
Innovus, IC Compiler II and Fusion Compiler were not found there. No matching
license-environment variable names were present. This does not establish their
absence from unsearched locations. Embedded Yosys and ABC are available through
the linked CLI; no commercial installation, purchase or license checkout was
performed.

Run the reusable comparison inside the existing 64 GiB cgroup:

```sh
python3 test/embedded_yosys/pipeline_regression.py \
  --binary build-embedded/verilog2plsav \
  --runner build-embedded/further-area-validator-runtime/mapped_cpu_sim \
  --trace build-embedded/further-area-validator-runtime/saved_cpu_trace \
  --repo . --baseline build-embedded/industrial-async-baseline-20261013 \
  --approved-contract-deltas build-tests/further-area-native-receipts/approved-contract-deltas.json \
  --include-original \
  --output build-embedded/further-area-candidate-validation
```

It checks 16 O1..O4 exports, monotonic actual SAV/PE costs, baseline cost
nonregression, all placed elements and physical pin references. Both demo SAVs
are simulated at every level. All 13 larger program fixtures are exported and
loaded into the simulator; their public registers/status, UART byte
sequence, debug scans and exact halt cycles must match the baseline. Candidate
exports run with synthesis executables absent from PATH. The trace comparator
loads immutable baseline and candidate SAVs and compares every public output
after both clock phases, through reset, execution, stopped hold and debug scans.
Reports and full phase traces stay in the specified output
directory. `--include-original` adds the full original's four strict exports
without applying the compact CPUs' 5000-element limit. Its asynchronous-reset
functionality is verified separately by `async_reset_acceptance`.

The separate validator runtime contains the immutable baseline simulator binary
and a corrected `libphyengine.so`; the original frozen directory is unchanged.
Binary and library hashes are recorded, and `LD_LIBRARY_PATH` selects the
library alongside the simulator.

The only new native model changes are the Half/Full Subtractor disconnected
output guards: compute when either output is connected and publish only to
connected outputs. Fully connected four-state formulas, attributes and C ABI
shape are unchanged. The exact two old/new header hash pairs are approved by
`build-tests/further-area-native-receipts/approved-contract-deltas.json`, SHA256
`948a53a21a1b3ca8e79d0d300f449a8afcd32b19b5f622a54c9c68bbec38521b`.
Its immutable proofs cover 240 native four-state input/output-connection cases,
672 loaded-SAV transitions, exhaustive cut vectors and the coherent native suite.
No new HalfAdder, FF, clock-engine or asynchronous-helper delta is approved.
The manifest cannot approve CPU RTL changes. Both SAV versions use the same
recorded candidate library; the immutable baseline library stays intact.

The independent Icarus async oracle passed both process orders at O1..O4, both
cold clock levels (313/314 phases), and the unchanged original CPU (105 phases).
Source JSON and reloaded strict SAV outputs are checked in four states; only
source-unspecified startup bits are unconstrained. Data and enable settle while
the clock is held before an edge, as required by physical feedback/enable
gates. Reset assertion/release and the clock edge still change atomically.
The old baseline rejects strict export and its lossy SAV fails the known-bit
oracle. See [the async acceptance contract](async_reset_README.md).

Combinational cuts require exhaustive mapping regressions. The two native
header changes received a coherent rebuild of the existing 63 native synthesis
tests and all-digital-model smoke test (64 total). The build passed in 457.096
seconds and CTest in 62.018 seconds; all 253 selected input hashes were identical
before and after. Its immutable `proof-native64.json` is under
`build-tests/further-area-native-receipts`, SHA256
`a22ba11aa03fa356554e6201df77e771efbfd0810ceeba6ebd2a79daa6f7fca8`.
The complete product CTest also passed 15/15 in 184.14 seconds, with production
source and binary hashes unchanged.

Final frozen-runner validation passed all 16 basic-CPU exports at O1..O4 and
all 13 saved programs, with 50,445 per-clock public-output comparisons through
reset, execution, halt and scans. It completed in 445.068 seconds. Costs are
monotonic, no profile/program regressed against its frozen SAV, every element
is placed, and all physical pin references are valid. Demo halt cycles remain
870 (RV32I) and 22 (8086); the RV32I selfcheck remains 18,217.
The strict original measures 12,703 elements at O1/O2 and 12,153 at O3/O4.
The complete pipeline receipt is
`build-embedded/further-area-candidate-validation/summary.json`, SHA256
`5a1be4efdb79344b1e054c84c5b801ad38ac3bb75ea1cff388eab2c90e7e16a4`.

An additive task-local copy of the frozen trace source compares exact
`logic_state` enums for every public output bit, including X/Z, while retaining
the original stimulus and numeric checks. It passed all 21 baseline/candidate
pairs and the same 50,445 phases. A negative control changes only the public
fault output to X: the frozen numeric reader accepts it as zero, while both
exact-enum checker builds reject it at the first reset edge. This closes the
legacy read-buffer X-to-zero coverage gap without changing production code.

Twenty completed comparisons use the recorded O0 checker. Its unfinished RV
selfcheck attempt was preserved and stopped because linear output lookup would
exceed its timeout. Only that unfinished comparison resumed with the identical
source compiled O2, passing in 168.477 seconds. No passed proof repeated. Every
pair records its checker hash; both builds share source SHA256
`8b599b541c6877d5a2a3272633aa0557114f5ab7b96a93ff0b938080eefac6d6`
and the same runtime library. Scripts, source patch, build commands, interrupted
attempt and full traces are frozen under
`build-embedded/further-area-four-state-validator`; its `summary.json` SHA256 is
`fa91db1321568316e451ec8cd432163b63eefdc165e3ba625a2612b9d60d17f3`.

The five selected production ABC scripts also passed 138/138 binary
combinational partition equivalence checks, with matching production physical
scores. This supplements the sequential/source-oracle tests and does not claim
whole-CPU formal equivalence. The frozen receipt is
`build-embedded/further-area-candidate-validation/proof-selected-portfolio-cec.json`.

The combined immutable proof is
`build-embedded/further-area-candidate-validation/proof-final-validation.json`,
SHA256 `effc544cb7b2c08682b47f33f02a6611e9c41bff2c0c0da0470d56d95de42251`.
Earlier async/kernel proofs stay in `build-tests/async-wave-native-receipts`.

The final linked CLI SHA256 is
`184ad858a3e06417d4ba42eea32911307b631aa2c1ad586fac8a12c35f10ba96`.
The independent frozen-runner runtime library SHA256 is
`f061761c5d3462baea5c492bfbba3e3927c4087044005871369b45905307fc0e`.
Tests ran in `uwvm-debug-core3-v48-20261011`, with an enforced 64 GiB memory
limit and no swap. The container's cumulative peak was 50.06 GiB and all OOM
event counters remained zero; this peak includes the team's concurrent builds.
