# 8086 instruction subset

This is a functional multicycle CPU using real 8086 instruction encodings. It is not a complete 8086 and does not reproduce the original chip's bus timing or prefetch queue.

`x8086_top.v` contains a byte ROM demo that computes AX=30, CX=20, BX=30, checks the result with CMP/JNZ, and executes HLT. `x8086_core.v` exposes `imem_addr[19:0]` and `imem_data[7:0]` for an external addressable byte ROM or an eight-bit PhysicsLab input supplying the requested byte. The address is `(CS << 4) + IP`, truncated to 20 bits. An eight-bit input alone is not an addressable ROM.

The default boot address is CS:IP=`0000:0000`; `RESET_CS` and `RESET_IP` configure it. Reset is synchronous and must be held low across a rising clock edge. The general registers AX, CX, DX, BX, SP, BP, SI, DI and the implemented flags reset to zero.

Supported instructions:

- MOV reg16,imm16 (`B8..BF`) and register MOV (`89`, `8B`, ModRM `mod=11`).
- Register ADD/SUB/CMP/AND/OR/XOR in both operand directions (`01/03`, `29/2B`, `39/3B`, `21/23`, `09/0B`, `31/33`).
- AX-immediate ADD/SUB/CMP/AND/OR/XOR (`05`, `2D`, `3D`, `25`, `0D`, `35`).
- Immediate groups `81` and `83`: `/0 ADD`, `/1 OR`, `/4 AND`, `/5 SUB`, `/6 XOR`, `/7 CMP`; `83` sign-extends the immediate byte.
- INC/DEC reg16 (`40..4F`), JZ/JNZ rel8 (`74/75`), JMP rel8/rel16 (`EB/E9`), HLT (`F4`), NOP (`90`).

CF/ZF/SF/OF implement the documented arithmetic and logical behavior; INC/DEC preserve CF, MOV preserves all flags, and CMP preserves its destination. PF/AF, memory operands, stack operations, segment-changing instructions, interrupts, and other opcodes are outside this subset. Unsupported opcodes set `faulted` with code 1; memory ModRM forms use code 2; unsupported group extensions use code 3. Faults stop fetch and inhibit further register writes. `halted` means HLT specifically.

Encoding and flag behavior follow the [Intel instruction reference](https://www.intel.com/content/dam/www/public/us/en/documents/manuals/64-ia-32-architectures-software-developer-vol-2a-manual.pdf) in its 16-bit forms.

`x8086_subset_tb.v` exercises register mappings, immediate groups, sign extension, arithmetic overflow/borrow, INC/DEC carry preservation, conditional and relative jumps, default ROM execution, configurable CS:IP, and fault handling. Run it with an independent Verilog simulator, then verify the mapped PE/PhysicsLab circuit through the embedded synthesis bridge.

From the repository root, inside the designated SSH Linux 64 GiB cgroup:

```sh
task-tools/iverilog/extracted/usr/bin/iverilog \
  -B task-tools/iverilog/extracted/usr/lib/x86_64-linux-gnu/ivl \
  -g2012 -Itest/0033.8086_subset -s x8086_subset_tb \
  -o build-tests/x8086_subset_behavior test/0033.8086_subset/x8086_subset_tb.v
task-tools/iverilog/extracted/usr/bin/vvp build-tests/x8086_subset_behavior
```

`mapped_programs.json` and `x8086_mapped_programs.v` contain the corresponding 12 program fixtures and expected public register, flag and status outputs for mapped PE/PhysicsLab checks. They are separate from the default ROM demo used for element counts.
