# Compact multicycle RV32I example

`rv32i_top.v` is a functional multi-module CPU with an internal instruction ROM, one data word (4 bytes at addresses 0..3), and a byte UART write port at `0x10000000`. The demo stores and reloads this word. `rv32i_memory.v` has a `RAM_BYTES` parameter whose default remains 8 bytes for the broader tests. `rv32i_core.v` exposes separate byte instruction/data interfaces for an external addressable ROM/RAM. An eight-bit PhysicsLab input can supply the currently requested byte; it is not itself an addressable ROM.

The core serializes four-byte instruction fetch and its two register reads. It has a rotating 31-word x1..x31 register ring with x0 hard-wired zero, one scalar ALU reused for 32 steps per arithmetic/logic/comparison operation, and iterative one-bit shifts. The scalar ALU also computes PC increments and effective addresses. Each architectural word reaches the read/write front once every 31 clocks; read and write handshakes can wait up to 31 clocks. EXECUTE/final-shift/final-load state remains frozen until write acceptance. The diagnostic port is serialized: set `debug_reg[4:0]` and `debug_byte[1:0]`, continue clocking, and wait for `debug_valid` before sampling `debug_data[7:0]`. Changing the selector invalidates a captured byte until the requested register returns to the ring front. After halt the ring continues rotating without architectural writes, so all 31 registers can be inspected without parallel debug-mirror banks. Query each of four bytes to reconstruct a register; x0 reads zero immediately. Timing is multicycle and depends on register position, instruction, shift amount and memory width; it is not the timing of the original monolithic example. Instruction and data memories respond combinationally; a store byte is sampled on the rising edge while `dmem_write` is high. All transfers are little endian.

Supported instructions are ADD/SUB, AND/OR/XOR, SLT/SLTU, SLL/SRL/SRA and their immediate forms; LUI/AUIPC; JAL/JALR; BEQ/BNE/BLT/BGE/BLTU/BGEU; LB/LBU/LH/LHU/LW and SB/SH/SW; FENCE and FENCE.I (no cache, treated as no-ops); ECALL and EBREAK (explicit execution-environment stop). This is an unprivileged RV32I execution subset, without RV32M, CSRs, privileged traps, interrupts, compressed instructions or atomics. Unsupported encodings set `faulted` with code 1; misaligned instruction/halfword/word accesses use code 3. ECALL/EBREAK set `halted` with `halt_reason` 1/2. Fault/halt inhibits further memory activity.

Reset is synchronous: hold `rst_n=0` through a rising clock edge. PC resets to the `RESET_PC` parameter (default zero), and control/status reset deterministically. x0 is always zero. Other general registers and RAM are not reset; software must initialize them before use. This is consistent with the [RISC-V reset-state allowance](https://docs.riscv.org/reference/isa/priv/machine.html). Instruction semantics and four-byte instruction alignment follow [RV32I](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv32.html).

The ROM demonstration initializes all registers it uses, adds 10+20, stores and reloads 30, branches on the result, writes x10=1 and executes EBREAK. Expected architectural values (read through the debug scan) are x1=10, x2=20, x3=x4=x5=30, x10=1; status outputs are `done=1`, `halted=1`, `faulted=0`, `halt_reason=2`. `done` tracks bit zero of writes to x10 and starts at zero on reset.

`rv32i_compact_tb.v` independently exercises 11 programs covering arithmetic, logic, shifts, comparisons, jumps/links, all six branch conditions taken and not taken, backward loops, memory widths/sign extension, UART, fences, environment stops and illegal/alignment faults. Run from the repository root, inside the designated SSH Linux 64 GiB cgroup:

```sh
task-tools/iverilog/extracted/usr/bin/iverilog \
  -B task-tools/iverilog/extracted/usr/lib/x86_64-linux-gnu/ivl \
  -g2012 -Itest/0034.riscv_compact -s rv32i_compact_tb \
  -o build-tests/rv32i_compact_behavior test/0034.riscv_compact/rv32i_compact_tb.v
task-tools/iverilog/extracted/usr/bin/vvp build-tests/rv32i_compact_behavior
```

Icarus is downloaded and extracted under `task-tools`; it is not installed as a system package. Mapped PE/PhysicsLab tests and exported-element counts must also be checked through the embedded Yosys/ABC path; passing RTL simulation alone does not establish mapped-circuit behavior or the 5000-element target.

`rv32i_selfcheck_top.v` is a separate test fixture with a larger ROM and the default 8-byte RAM. Its program checks the same instruction families using ordinary instructions, emits UART byte `0x41`, sets `done=1` and stops with ECALL on success. `mapped_programs.json` records its expected public outputs and a 100000-clock budget. The scalar-ALU RTL selfcheck completes in 18217 clocks; this fixture is separate from the compact demo used for element counts.

`rv32i_scalar_alu_tb.v` compares 1417 scalar-ALU operations against independent 32-bit arithmetic, logical and signed/unsigned comparison expressions. It covers boundary/random inputs, a delayed result-consume handshake, attempted restart while a result is pending, and reset during an operation. Compile and run it with the same command above, substituting the testbench filename and top module.
