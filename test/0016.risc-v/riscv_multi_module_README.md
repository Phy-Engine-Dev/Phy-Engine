# Hierarchical full RISC-V reference

`riscv_multi_module.v` retains the architectural execution, RV32M iteration, CSR/MMIO and trap logic of the unchanged `risc-v.v`. It extracts instruction ROM, decode/immediates, register-read muxes, arithmetic shift right and multiply/divide datapath steps into seven real modules.

This variant uses synchronous reset for direct PhysicsLab flip-flop compatibility. Hold reset low through a rising edge; its clock-edge execution then matches the golden core. It does not promise the golden core's immediate asynchronous reset behavior between edges. The ROM remains the existing functional `riscv_rom.vh` demonstration.

`riscv_hierarchy_tb.v` compares PC/instruction, all 31 general registers, all 16 RAM words, CSR state, MUL/DIV state and external outputs against the golden core at every clock edge, including a second reset/restart. The compact RV32I alternative at `../0034.riscv_compact` deliberately uses a different multicycle architecture and excludes RV32M/CSR support.
