# Independent asynchronous-reset acceptance

The Icarus oracle checks both reset polarities, both clock edges, reset values
0 and 1, enabled FFs, reset priority, old-value cascades, and ordinary synchronous
FFs driven by asynchronous FF outputs. The second source module reverses process
declaration order. Both cold clock levels are tested without a prior reset.

Data and enable settle while the clock is held before an active edge. This is
the setup requirement of the mapped physical feedback/enable gates. Reset does
**not** need to wait for that setup phase: reset assertion or release and the
clock edge are still applied atomically. The test retains simultaneous
assertion/edge and release/edge cases, repeated reset pulses without a clock,
and reset assertion/release while the clock remains high or low.

`original_riscv_async_oracle_tb.v` runs the unchanged original `risc-v.v` and
default ROM five times, including resets after `done=1`. It checks `done`,
`uart_valid` and `uart_data` against the RTL at every sampled phase. The default
ROM performs arithmetic, store/load and a branch; it does not transmit UART.

Every RTL-known output bit must be binary and equal in both source JSON and
the reloaded actual SAV. Physical outputs use the four-state `logic_state`
accessor, so X/Z cannot silently count as 0. Only the RTL's unspecified startup
bits are unconstrained; all fixture outputs must be defined from phase 5 and
all original-CPU outputs from its first reset at phase 3.

Run inside the existing SSH Linux 64 GiB cgroup:

```sh
python3 test/embedded_yosys/async_reset_validation.py \
  --binary build-embedded/verilog2plsav \
  --check build-embedded/async_reset_roundtrip --repo . \
  --output build-embedded/async-reset-acceptance \
  --baseline-binary build-embedded/industrial-baseline-20261013/bin/verilog2plsav
```

The optional `--iverilog-root` points to the isolated `usr` tree containing
`bin/iverilog`, `bin/vvp`, and `lib/x86_64-linux-gnu/ivl`. It defaults to the
existing extracted tool tree. `--original-all-levels` additionally runs the
original CPU at O1..O3; the default checks it at O4 and both fixture tops at
all four levels. The old baseline must reject strict export and demonstrate a
saved-state mismatch when its lossy mode is used. Summary reports pin exact
source, engine, binary and runtime hashes, actual SAV costs and the timing
contract. Synthesis executables are absent from PATH during product checks.

The 2026-10-14 corrected-CLI receipt is
`receipts/async-string-regression-20261014.json`. All 12 exports and 20
source-JSON/strict-SAV comparisons passed, including the original CPU at
O1..O4 and 5436 sampled phases. Its companion cgroup receipt records
`memory.max=68719476736` and `memory.swap.max=0`. The earlier failed run is
retained remotely: it stopped before circuit comparison because a packed
128-byte filename truncated the long output path. Both oracle benches now
use a SystemVerilog string. The old compiler still rejects strict export,
and its lossy SAV fails the independent reset-state comparison as expected.
