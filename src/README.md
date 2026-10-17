# Verilog CLI Tools: `verilog2plsav` and `verilog2penl`

This document describes the command-line parameters for the two Verilog front-end tools shipped in `src/`:

- `verilog2plsav`: embedded Yosys/ABC -> direct JSON-to-PE mapping -> PhysicsLab `.sav` (with IO auto-placement and auto-layout).
- `verilog2penl`: Verilog -> PE-NL export (`.penl`, LevelDB-backed), optionally synthesizing to primitives.

The built-in `--help` output is intentionally short. This README expands each option with usage guidance, interactions, and practical examples.

## Embedded Yosys build and CPU examples

The default `verilog2plsav` frontend uses the pinned sources in
`third-parties/yosys`. Yosys and ABC are statically linked into the converter.
Its technology maps are embedded, so conversion does not require a separate
`yosys`/`abc` executable or a Yosys installation directory. Build dependencies
are CMake 3.28+, a C++20 compiler, Ninja or Make, Python 3, flex, bison and m4.

```sh
cmake -S src -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPHY_ENGINE_USE_LEVELDB=OFF -DPHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS=ON
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure

build/verilog2plsav riscv.sav test/0034.riscv_compact/rv32i_top.v \
  --top rv32i_top -O4 --strict-export --report
build/verilog2plsav 8086.sav test/0033.8086_subset/x8086_top.v \
  --top x8086_top -O4 --strict-export --report
```

`PHY_ENGINE_YOSYS_BUILD_JOBS` limits dependency build parallelism (default 8).
`PHY_ENGINE_YOSYS_TOOLS_ROOT` optionally points at an isolated directory
containing `usr/bin/{flex,bison,m4}` and `usr/share/bison`. Set
`PHY_ENGINE_ENABLE_EMBEDDED_YOSYS=OFF` for a legacy-only build.

`test/0034.riscv_compact` implements a modular, multicycle RV32I subset with a
shared ALU, serialized memory bus and iterative shifter. Its top includes a
working byte ROM, small RAM and UART demo. `test/0033.8086_subset` uses actual
16-bit 8086 MOV/arithmetic/logic/jump/HLT encodings; its README lists the exact
supported forms. Both use synchronous reset and provide an external-memory
core as well as a self-contained ROM demonstration. The original RISC-V and
toy 8086 examples remain available separately.

`--compact-io` is enabled by default with Yosys. Complete groups of eight bus
bits map to one PhysicsLab byte input/display, preserving bit order. Byte
inputs supply a byte value; they do not implement addressable ROM storage.
Full/Half Adder and Subtractor mappings, shared register controls and existing
flip-flop complementary output pins further reduce physical element count.
The converter reports both Yosys cell count and the actual exported PhysicsLab
element count; they are different metrics.

The optional CTest checks exercise direct JSON import, full/half-adder and
subtractor mapping, enabled FF semantics, physical pin/byte-IO round trips, and CPU execution before
and after SAV serialization. The export acceptance test runs all four profiles
from an isolated executable copy with no synthesis programs on PATH, checks
every wire endpoint, and requires each `-O4` CPU export to contain at most 5000
elements. Its generated SAVs and `summary.json` are in `build/cpu-exports/`.

Measured `-O4` exports in the existing SSH Linux 64 GiB cgroup:

| Top | Previous pipeline | Current physical elements | Storage included |
| --- | ---: | ---: | --- |
| `rv32i_top` | 4806 | 4574 | Demo ROM, 4-byte data RAM and UART |
| `rv32i_core` | 4591 | 4417 | External instruction/data byte interfaces |
| `x8086_top` | 2411 | 2178 | Demo byte ROM |
| `x8086_core` | 2369 | 2146 | External instruction byte interface |

These counts include all I/O and macros, use complete wiring and layout, and
come from the serialized SAV rather than Yosys gate estimates. The comparison
keeps the CPU RTL, instruction set and cycle timing fixed. They describe
the supplied basic CPU configurations. The larger RV32I selfcheck fixture has
a separate program ROM/default 8-byte RAM; its size is recorded separately.
The previous pipeline is the frozen asynchronous-reset-correct release. The
current reduction changes synthesis and physical mapping while preserving the
CPU sources and clock counts. The original RV32M/CSR example remains a larger
reference and is not covered by the 5000-element acceptance target. It now
exports strictly with 12153 elements (previously 12206),
preserving asynchronous reset; its unchanged RTL, imported JSON and saved
circuit pass the independent reset/restart oracle. The earlier 12700-element
reference converted asynchronous reset to clocked reset and was lossy.
Arithmetic in the compact implementation takes 32 ALU steps and
register access can wait for the 31-word ring; this is explicit clocked resource
reuse, rather than a Verilog simulation delay.

The frozen release passed 15 product tests and all 64 native regression tests in
the existing SSH Linux 64 GiB cgroup, with no OOM events. All 13 saved CPU
programs retain their halt cycles. A supplemental reader compares exact
four-state values for every public output bit in 21 baseline/candidate SAV
pairs, covering 50,445 phases; an injected-X negative control verifies that
unknown output values cannot pass as zero. The final selected ABC scripts also
pass 138 binary combinational partition-equivalence checks. The macro, register
and async-reset tests separately cover the mapping after ABC.

## Common Concepts (Both Tools)

### Input Verilog and Includes

`IN.v` is read as text. Verilog `include` directives are resolved relative to the directory of `IN.v` (filesystem include resolver).

### Selecting the Top Module: `--top`

For embedded Yosys, an omitted `--top` uses Yosys `hierarchy -auto-top`.
The native frontend and `verilog2penl` use this heuristic:

1) Prefer a module that is not instantiated by any other module.
2) If there are multiple candidates, choose the one with the most ports.
3) If there are no candidates, fall back to the last parsed module.

Use `--top TOP_MODULE` to override this behavior explicitly.

### Optimization Levels: `-O*` / `--opt-level`

Embedded `verilog2plsav` accepts `-O1` through `-O4` and defaults to `-O2`.
Parsing, hierarchy elaboration and synthesis all run inside Yosys; the final
PhysicsLab conversion remains in Phy-Engine. `-ON` tries the bounded Yosys
candidate portfolio available at levels 1 through N, imports each candidate
into a temporary PE netlist to measure physical cost, and retains the winning
Yosys JSON. Physical model count is the primary objective; estimated connection
count and maximum net degree break ties. More search effort therefore cannot
increase the number of mapped components. These graph estimates describe
connectivity, not routed wire length, congestion or ASIC timing.

| Level | Additional candidates |
| --- | --- |
| `-O1` | Fast coarse optimization and ABC DC2 mapping |
| `-O2` | Standard Yosys synthesis and ABC DAG/choice mapping |
| `-O3` | Bounded resource sharing with arithmetic macros; fast coarse optimization with DAG/choice mapping; RTL FSM encoding with arithmetic macros |
| `-O4` | Area-oriented rewrite/refactor mapping; priority-cut mapping with bounded area-flow and exact-area rounds; two bounded resubstitution candidates |

Level 3/4 candidates also run an exact binary two-/three-input cut matcher
after ABC. It maps parity, majority and paired sum/carry cones to existing
PhysicsLab Full/Half Adder and Subtractor elements, including profitable
complemented inputs and outputs. Subtractor borrow outputs use the actual
library functions and pin order. Replacement accounts for surviving shared fanout and the cost of
extra inversions. The matcher bounds cut depth/count and replacements, leaves
clock fan-in intact, and does not use X/Z constants as don't-cares. `--report`
prints the winning candidate, model count and graph estimates. Clock boundaries
and the input design's cycle latency are preserved.

The nine-candidate portfolio includes two area resubstitution scripts with
12-input windows and at most three replacement nodes, followed by bounded
rewrite, refactor and area mapping. Selection uses the cost after physical
mapping, so a smaller ABC network alone does not determine the winner.
Synchronous enabled register banks share reset/enable controls, and generated
register gates reuse identical explicit primitive gates. Direct inversions of
D/JK outputs can use the physical complementary output pin when the net has a
single known driver and is outside clock/reset/control feedback. The native
netlist remains intact; this pin reuse is enabled for the Yosys CLI export.
The enabled-register mappings are checked against the existing four-state
model, and the asynchronous-reset circuit retains its prior behavior.

The implemented area search and multi-output technology mapping follow the
same kinds of optimization objectives used in larger synthesis flows. The
current PhysicsLab library supplies no generic multi-bit register bank or
glitch-safe clock-gating cell, and this converter has no ASIC PVT/UPF/MMMC
model. Its graph tie-breakers are not physical timing or power optimization.
The commercial-tool comparison, target-library reasoning and reproducible
frozen-baseline checks are documented in
[`physical_optimization_notes.md`](../test/embedded_yosys/physical_optimization_notes.md).

Asynchronous-reset DFF/DFFE cells use a shared reset-history circuit and
ordinary PhysicsLab D/JK flip-flops and gates. Reset changes the visible state
without a clock edge; releasing reset retains the reset value until the next
effective edge. Enabled registers retain that value on a disabled edge.
The reset-history circuit is shared by registers with the same clock, raw reset
and reset polarity, and handles both reset values and clock/reset polarities.
The native `DFF_ARSTN` exporter uses the same circuit instead of dropping its
reset pin. No Random Generator approximation or clock buffers are used.

The digital scheduler publishes combinational and stateful node changes at the
end of each delta round. Simultaneous reset and clock events therefore read the
same old state, including transfers from asynchronous to ordinary registers.
SAV validation reads four-state outputs directly so X/Z cannot pass as zero.
Independent Icarus reset oracles are optional build tests:

```sh
cmake -S src -B build -DPHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS=ON \
  -DPHY_ENGINE_BUILD_RTL_ORACLE_TESTS=ON \
  -DPHY_ENGINE_IVERILOG_TOOLS_ROOT=/path/to/iverilog/prefix
cmake --build build --target verilog2plsav async_reset_roundtrip native_async_export
ctest --test-dir build -R 'async_reset|native_async_export' --output-on-failure
```

The gate-level oracle applies data and enable before the sampling edge so their
combinational input paths are settled. Reset/clock assertion and release
coincidences remain explicit tests. This is the normal data/enable setup
contract; arbitrary zero-time data changes at a clock edge are not an
equivalence guarantee or a calibrated PhysicsLab nanosecond timing model.

The strict exporter still rejects unsupported level-sensitive latch mappings
and explicit FF power-on values of one. Those initialization controls are
separate from asynchronous reset. The included compact CPU designs use
synchronous reset, held across a rising edge, and initialize their working state
in hardware or software before use.

`--frontend native` selects the retained PE compiler and optimizer. The following
legacy levels and tuning flags apply to that frontend and to `verilog2penl`:

- `-O0`: Minimal / baseline synthesis.
- `-O1`, `-O2`: Increasingly aggressive "cheap" optimization passes.
- `-O3`: Fast medium-strength tier (bounded rewrites/resub/sweep; no QM/techmap/decompose fixpoint). Intended as a ~seconds-level option between `O2` and `O4`.
- `-O4`: Strong tier (full fixpoint-ish pipeline; historically this was the old `O3`).
- `-Omax` / `-O5`: "Budgeted multi-start search" mode. Runs the `O4` pipeline repeatedly under budgets (timeout / iteration count / per-pass caps), keeping the best solution found.
- `-Ocuda`: Shorthand for `-Omax` (i.e. `-O5`) + enabling CUDA-assisted optimization. It may also increase some default bounded windows to improve quality (see CUDA sections).
  - If you want to keep the same optimization knobs as `-O5` but just enable CUDA acceleration, use `-O5 --cuda-opt`.
  - If you want `-Ocuda` to also expand some bounded windows by default, pass `--cuda-expand-windows`.

You can also specify `--opt-level N` where `N` is `0..5`. If present, `--opt-level` overrides `-O*`.

Native-only `verilog2plsav` builds default to `-O1`. `verilog2penl` and the
`pe_synth_options` API keep their `-O0` default. Explicit `--frontend native -O0`
remains available for baseline comparisons.

Vector assignments and `case` expressions share their expression graph while
the procedural input environment is unchanged. At `-O1` and above, identical
primitive networks are also merged before adder/multiplier macro recognition,
so repeated arithmetic does not become multiple opaque macro elements.

### Component count and controlled latency

A Verilog module describes a circuit; its module count does not determine the
number of physical gates, registers, or multiplexers in a PhysicsLab export.
For large CPU designs, use the Yosys profiles and measure exported elements.
Meeting a fixed area target can also require an explicitly shared datapath.

Adding `#N` does not cause arithmetic resources to be reused. Yosys ignores
such simulation delays under RTL synthesis semantics. The native frontend models them as tick-based
`TICK_DELAY` elements, but the current PhysicsLab exporter maps those elements
to `Yes Gate` and drops their timing. `--strict-export` rejects this lossy mapping.

To trade latency for fewer arithmetic resources, implement a clocked state
machine that reuses a datapath across cycles, with explicit `start`, `busy`, and
`done`/`valid` signals. For example, one shift/add step per clock can replace a
fully parallel multiplier. A `for` loop inside `always @*` still describes
unrolled combinational hardware, even if its source file is named “serial”.
The RISC-V example in `test/0016.risc-v/risc-v.v` already uses multicycle MUL/DIV;
expression sharing reduces its export without adding clock cycles.

Traditional synthesis tools retain arithmetic cells long enough to perform
resource sharing before gate mapping. See the primary documentation for
[Yosys `opt_share`](https://yosyshq.readthedocs.io/projects/yosys/en/0.31/cmd/opt_share.html)
and [Vivado delay control](https://docs.amd.com/r/2024.2-English/ug901-vivado-synthesis/Procedural-Timing-Controls).

### Safety vs. Aggressiveness: `assume_binary_inputs`

`--assume-binary-inputs` changes how unknown values are treated during optimization:

- When enabled, optimizations may treat `X/Z` as "don’t care / absent" in certain contexts to unlock stronger simplifications.
- When disabled, the optimizer preserves X-propagation semantics more conservatively.

Important: For designs that rely on `X/Z` behavior, disabling `--assume-binary-inputs` is safer.

### Omax Search Knobs (apply when `-Omax/-Ocuda` is used)

These flags control the outer "try multiple improvements" loop:

- `--opt-timeout-ms MS`
  - Wall-clock time limit for Omax. `0` disables the time limit.
- `--opt-max-iter N`
  - Maximum number of Omax attempts / restarts. Set to `0` to disable the loop (effectively disables Omax).
- `--opt-randomize`
  - Enables randomized search variants (useful for escaping local minima). Without this flag, Omax is deterministic.
- `--opt-rand-seed SEED`
  - Seed for randomized variants. Use this to reproduce results.
- `--opt-allow-regress`
  - Allow non-improving candidates to be kept. Without this flag, Omax only accepts improvements by default.

### Omax Correctness Guardrails

Omax can optionally sanity-check candidates against a pre-optimization reference:

- `--opt-verify`
  - Enables best-effort verification (combinational-only).
- `--opt-verify-exact-max-inputs N`
  - If the input count is <= `N`, perform an exhaustive equivalence check.
- `--opt-verify-rand-vectors N`
  - If not exhaustive, run random vector regression (bounded confidence).
- `--opt-verify-seed SEED`
  - Seed for verification vectors.

Note: This is a guardrail, not a formal proof for large sequential designs.

### Pass Budgets (performance/quality controls)

These flags cap the expensive inner loops. They apply to `O3`/`O4` and therefore also affect `Omax/-Ocuda`.

- `--qm-max-vars N`
  - Two-level minimization window size. `0` disables QM/Espresso.
- `--qm-max-gates N`
  - Max internal gates per two-level cone.
- `--qm-max-primes N`
  - Max prime implicants to consider (best-effort).
- `--qm-max-minterms N`
  - If non-zero: skip cones where `2^vars > N`.

- `--resub-max-vars N`
  - Resubstitution window size. `0` disables resub.
  - CPU-only path supports up to 6 vars (u64 truth-table).
  - With CUDA enabled, values up to 16 are supported via bitset truth tables.
- `--resub-max-gates N`
  - Cap internal gates for resub truth-table cones.

- `--sweep-max-vars N`
  - Sweep window size. `0` disables sweep.
  - CPU-only path supports up to 6 vars (u64 truth-table).
  - With CUDA enabled, values up to 16 are supported via bitset truth tables.
- `--sweep-max-gates N`
  - Cap internal gates for sweep truth-table cones.

- `--rewrite-max-candidates N`
  - Limits the number of candidate roots considered by rewriting (0 = unlimited).

- `--max-total-nodes N`, `--max-total-models N`, `--max-total-logic-gates N`
  - Global "growth guards". When set, optimization stops/rolls back best-effort if the netlist would grow past the limit.

### Cost Model (Omax objective)

Omax needs an objective to decide what is "better":

- `--opt-cost gate|weighted`
  - `gate`: minimize primitive gate instance count (includes `YES`).
  - `weighted`: minimize weighted sum of primitive instances (approximate "area").
- `--opt-weight-<GATE> N`
  - Set weights for the weighted objective. Supported gate names:
    - `NOT`, `AND`, `OR`, `XOR`, `XNOR`, `NAND`, `NOR`, `IMP`, `NIMP`, `YES`, `CASE_EQ`, `IS_UNKNOWN`

### Reporting

- `--report`
  - Prints a per-pass / per-iteration report, plus an Omax summary line when `-Omax/-Ocuda` is used.
- `--cuda-trace`
  - Collects per-pass CUDA telemetry and prints it as part of `--report` output (batch sizes, time, and CPU fallback reasons).

### CUDA Acceleration (build-time + runtime)

CUDA support is optional and must be built in. At runtime, CUDA usage is best-effort:

- Build-time: compile the tools with `-DPHY_ENGINE_ENABLE_CUDA_PE_SYNTH=ON` (see `include/phy_engine/verilog/digital/README.md` for build examples).
- Runtime flags:
  - `--cuda-opt`: enable CUDA-assisted optimization.
  - `--cuda-device-mask MASK`: bitmask of devices to use (`0` = all). Example: `3` uses GPU0 and GPU1.
  - `--cuda-min-batch N`: minimum cone batch size before offloading. Higher values reduce GPU overhead for small designs.
  - `--cuda-trace`: print per-pass CUDA stats (requires `--report`).

`-Ocuda` is a convenience mode: it implies `-Omax` and enables CUDA optimization. It also adjusts a few defaults to improve optimization quality and GPU utilization (e.g. larger sweep/resub windows and smaller `--cuda-min-batch`).

## Tool: `verilog2plsav`

### Purpose

Synthesizes a Verilog/SystemVerilog source through embedded Yosys and ABC,
imports its mapped netlist directly into PE models, then exports a PhysicsLab
`.sav`. The legacy Verilog subset compiler is selected with `--frontend native`.

### Usage

```
verilog2plsav OUT.sav IN.v [--top TOP_MODULE]
```

### Options

#### Synthesis and Optimization

The embedded frontend accepts `-O1..-O4`, `--top`, reporting and export/layout
options. PE pass-budget, Omax and CUDA flags apply to `--frontend native`.

- `--assume-binary-inputs` is **enabled by default** in `verilog2plsav`.
  Embedded Yosys uses binary RTL synthesis semantics; select the native frontend
  to use `--no-assume-binary-inputs` and its four-state simulation semantics.

#### Export and Layout

These flags control the `.sav` export and auto-layout:

- `--layout fast|cluster|spectral|hier|force`
  - Selects the layout algorithm used for placing the synthesized elements.
  - `fast` is the default; use `spectral`/`force` for potentially better quality at higher runtime.

- `--layout3d xy|hier|force|pack`
  - Enables 3D placement. The Z step is fixed at `0.02`.
  - `xy`: 2D layout + incremental Z lift
  - `hier`: hierarchical layering in Z
  - `force`: 3D force-directed
  - `pack`: pack in XY + Z lift

- `--layout3d-z-base Z`
  - Base Z coordinate used by the 3D layout variants (default: `0`).

- `--no-wires`
  - Disable auto wire generation.

- `--layout-step STEP`
  - Grid step for layout (default: `0.01`).

- `--layout-min-step STEP`
  - Minimum grid step when auto-refinement is enabled (default: `0.001`).

- `--layout-fill FACTOR`
  - Capacity safety factor (must be `>= 1.0`, default: `1.25`). Higher values reduce density/overlaps.

- `--no-layout-refine`
  - Disables step auto-refinement (faster, potentially worse placement).

- `--cluster-max-nodes N`
  - Controls cluster macro size for cluster layout (default: `24`).

- `--cluster-channel-spacing N`
  - Controls spacing between clustered regions (default: `2`).

### Examples

1) Fast baseline export:
```
verilog2plsav out.sav design.v -O2
```

2) Omax quality search with a hard time budget:
```
verilog2plsav out.sav design.v --frontend native -Omax --opt-timeout-ms 2000 --opt-max-iter 64 --report
```

3) CUDA-assisted Omax on two GPUs:
```
verilog2plsav out.sav design.v --frontend native -Ocuda --cuda-device-mask 3 --report
```

4) Make optimization cheaper by disabling heavy passes:
```
verilog2plsav out.sav design.v --frontend native -Omax --qm-max-vars 0 --resub-max-vars 0 --sweep-max-vars 0
```

## Tool: `verilog2penl`

### Purpose

Exports a PE netlist in PE-NL format (LevelDB-backed). This tool supports two workflows:

1) Default: store the Verilog module as a `VERILOG_MODULE` block in a PE netlist, optionally with IO wrappers.
2) `--synth`: synthesize to PE primitives (no `VERILOG_MODULE`) before exporting.

### Usage

```
verilog2penl OUT.penl IN.v [--top TOP_MODULE]
```

Note: `verilog2penl` is built only when LevelDB support is enabled in the build configuration.

### Options

#### Output Layout and Export Mode

- `--layout file|dir`
  - `file` (default): output a single `.penl` file.
  - `dir`: output as a directory layout (useful for very large designs / different storage constraints).

- `--mode full|structure|checkpoint`
  - `full` (default): export structure + runtime state.
  - `structure`: export structure only.
  - `checkpoint`: export runtime/checkpoint only.

- `--overwrite`
  - Overwrite existing output.

#### IO Modeling and Semantics

- `--no-io`
  - Do not generate `INPUT/OUTPUT` models for the module ports.

- `--allow-inout`
  - Allow inout ports. Requires `--no-io` (because IO wrapper generation assumes pure in/out).

- `--allow-multi-driver`
  - Allow multi-driver digital nets (unsafe for many designs unless you know what you are doing).

#### Synthesis Mode

- `--synth`
  - Actually run PE synthesis and export primitives.
  - When `--synth` is NOT set, optimization flags (`-O*`, budgets, etc.) are parsed but synthesis is not performed.

#### Optimization Defaults

All "Common Concepts" options apply, with one key default:

- `--assume-binary-inputs` is **disabled by default** in `verilog2penl`.

### Examples

1) Export structure only without synthesis:
```
verilog2penl out.penl design.v --mode structure
```

2) Synthesize and export primitives with conservative X/Z behavior:
```
verilog2penl out.penl design.v --synth -O3 --no-assume-binary-inputs --report
```

3) CUDA-assisted, higher-quality synthesis to primitives:
```
verilog2penl out.penl design.v --synth -Ocuda --cuda-device-mask 3 --report
```

## Practical Tuning Tips

- If `-Omax` is too slow: start by lowering `--opt-max-iter`, disabling expensive passes (`--qm-max-vars 0`), and/or shrinking window sizes (`--resub-max-vars`, `--sweep-max-vars`).
- If `-Ocuda` does not appear to use the GPU: reduce `--cuda-min-batch`, and make sure you built with `PHY_ENGINE_ENABLE_CUDA_PE_SYNTH=ON`.
- If results look "too aggressive" for X/Z-heavy designs: disable `--assume-binary-inputs`.

The complete trained byte-input chat example is documented in
[`test/0035.chat_llm/README.md`](../test/0035.chat_llm/README.md). It shares one
integer multiplier across neural inference and exports a scrollable 8 × 4
grid of native eight-bit displays. Its export checks include every clock and
I/O component in the 10,000-element limit; RTL and saved-circuit replay are
registered with `PHY_ENGINE_BUILD_CHAT_TESTS`.
