`timescale 1ns/1ps
`include "risc-v.v"
`include "riscv_multi_module.v"
module riscv_hierarchy_tb;
  reg clk=0,rst_n=0;
  wire golden_done,hierarchical_done,golden_uart_valid,hierarchical_uart_valid;
  wire [7:0] golden_uart_data,hierarchical_uart_data;
  integer cycle,pass;
  riscv_top golden(.clk(clk),.rst_n(rst_n),.done(golden_done),.uart_valid(golden_uart_valid),.uart_data(golden_uart_data));
  riscv_multi_module hierarchical(.clk(clk),.rst_n(rst_n),.done(hierarchical_done),.uart_valid(hierarchical_uart_valid),.uart_data(hierarchical_uart_data));
  always #5 clk=~clk;
  task compare;
    begin
      if(golden.pc!==hierarchical.pc) $fatal(1,"hierarchy mismatch pc at cycle %0d",cycle);
      if(golden.instr!==hierarchical.instr) $fatal(1,"hierarchy mismatch instr at cycle %0d",cycle);
      if(golden.x1!==hierarchical.x1) $fatal(1,"hierarchy mismatch x1 at cycle %0d",cycle);
      if(golden.x2!==hierarchical.x2) $fatal(1,"hierarchy mismatch x2 at cycle %0d",cycle);
      if(golden.x3!==hierarchical.x3) $fatal(1,"hierarchy mismatch x3 at cycle %0d",cycle);
      if(golden.x4!==hierarchical.x4) $fatal(1,"hierarchy mismatch x4 at cycle %0d",cycle);
      if(golden.x5!==hierarchical.x5) $fatal(1,"hierarchy mismatch x5 at cycle %0d",cycle);
      if(golden.x6!==hierarchical.x6) $fatal(1,"hierarchy mismatch x6 at cycle %0d",cycle);
      if(golden.x7!==hierarchical.x7) $fatal(1,"hierarchy mismatch x7 at cycle %0d",cycle);
      if(golden.x8!==hierarchical.x8) $fatal(1,"hierarchy mismatch x8 at cycle %0d",cycle);
      if(golden.x9!==hierarchical.x9) $fatal(1,"hierarchy mismatch x9 at cycle %0d",cycle);
      if(golden.x10!==hierarchical.x10) $fatal(1,"hierarchy mismatch x10 at cycle %0d",cycle);
      if(golden.x11!==hierarchical.x11) $fatal(1,"hierarchy mismatch x11 at cycle %0d",cycle);
      if(golden.x12!==hierarchical.x12) $fatal(1,"hierarchy mismatch x12 at cycle %0d",cycle);
      if(golden.x13!==hierarchical.x13) $fatal(1,"hierarchy mismatch x13 at cycle %0d",cycle);
      if(golden.x14!==hierarchical.x14) $fatal(1,"hierarchy mismatch x14 at cycle %0d",cycle);
      if(golden.x15!==hierarchical.x15) $fatal(1,"hierarchy mismatch x15 at cycle %0d",cycle);
      if(golden.x16!==hierarchical.x16) $fatal(1,"hierarchy mismatch x16 at cycle %0d",cycle);
      if(golden.x17!==hierarchical.x17) $fatal(1,"hierarchy mismatch x17 at cycle %0d",cycle);
      if(golden.x18!==hierarchical.x18) $fatal(1,"hierarchy mismatch x18 at cycle %0d",cycle);
      if(golden.x19!==hierarchical.x19) $fatal(1,"hierarchy mismatch x19 at cycle %0d",cycle);
      if(golden.x20!==hierarchical.x20) $fatal(1,"hierarchy mismatch x20 at cycle %0d",cycle);
      if(golden.x21!==hierarchical.x21) $fatal(1,"hierarchy mismatch x21 at cycle %0d",cycle);
      if(golden.x22!==hierarchical.x22) $fatal(1,"hierarchy mismatch x22 at cycle %0d",cycle);
      if(golden.x23!==hierarchical.x23) $fatal(1,"hierarchy mismatch x23 at cycle %0d",cycle);
      if(golden.x24!==hierarchical.x24) $fatal(1,"hierarchy mismatch x24 at cycle %0d",cycle);
      if(golden.x25!==hierarchical.x25) $fatal(1,"hierarchy mismatch x25 at cycle %0d",cycle);
      if(golden.x26!==hierarchical.x26) $fatal(1,"hierarchy mismatch x26 at cycle %0d",cycle);
      if(golden.x27!==hierarchical.x27) $fatal(1,"hierarchy mismatch x27 at cycle %0d",cycle);
      if(golden.x28!==hierarchical.x28) $fatal(1,"hierarchy mismatch x28 at cycle %0d",cycle);
      if(golden.x29!==hierarchical.x29) $fatal(1,"hierarchy mismatch x29 at cycle %0d",cycle);
      if(golden.x30!==hierarchical.x30) $fatal(1,"hierarchy mismatch x30 at cycle %0d",cycle);
      if(golden.x31!==hierarchical.x31) $fatal(1,"hierarchy mismatch x31 at cycle %0d",cycle);
      if(golden.mem0!==hierarchical.mem0) $fatal(1,"hierarchy mismatch mem0 at cycle %0d",cycle);
      if(golden.mem1!==hierarchical.mem1) $fatal(1,"hierarchy mismatch mem1 at cycle %0d",cycle);
      if(golden.mem2!==hierarchical.mem2) $fatal(1,"hierarchy mismatch mem2 at cycle %0d",cycle);
      if(golden.mem3!==hierarchical.mem3) $fatal(1,"hierarchy mismatch mem3 at cycle %0d",cycle);
      if(golden.mem4!==hierarchical.mem4) $fatal(1,"hierarchy mismatch mem4 at cycle %0d",cycle);
      if(golden.mem5!==hierarchical.mem5) $fatal(1,"hierarchy mismatch mem5 at cycle %0d",cycle);
      if(golden.mem6!==hierarchical.mem6) $fatal(1,"hierarchy mismatch mem6 at cycle %0d",cycle);
      if(golden.mem7!==hierarchical.mem7) $fatal(1,"hierarchy mismatch mem7 at cycle %0d",cycle);
      if(golden.mem8!==hierarchical.mem8) $fatal(1,"hierarchy mismatch mem8 at cycle %0d",cycle);
      if(golden.mem9!==hierarchical.mem9) $fatal(1,"hierarchy mismatch mem9 at cycle %0d",cycle);
      if(golden.mem10!==hierarchical.mem10) $fatal(1,"hierarchy mismatch mem10 at cycle %0d",cycle);
      if(golden.mem11!==hierarchical.mem11) $fatal(1,"hierarchy mismatch mem11 at cycle %0d",cycle);
      if(golden.mem12!==hierarchical.mem12) $fatal(1,"hierarchy mismatch mem12 at cycle %0d",cycle);
      if(golden.mem13!==hierarchical.mem13) $fatal(1,"hierarchy mismatch mem13 at cycle %0d",cycle);
      if(golden.mem14!==hierarchical.mem14) $fatal(1,"hierarchy mismatch mem14 at cycle %0d",cycle);
      if(golden.mem15!==hierarchical.mem15) $fatal(1,"hierarchy mismatch mem15 at cycle %0d",cycle);
      if(golden.csr_mstatus!==hierarchical.csr_mstatus) $fatal(1,"hierarchy mismatch csr_mstatus at cycle %0d",cycle);
      if(golden.csr_mtvec!==hierarchical.csr_mtvec) $fatal(1,"hierarchy mismatch csr_mtvec at cycle %0d",cycle);
      if(golden.csr_mepc!==hierarchical.csr_mepc) $fatal(1,"hierarchy mismatch csr_mepc at cycle %0d",cycle);
      if(golden.csr_mcause!==hierarchical.csr_mcause) $fatal(1,"hierarchy mismatch csr_mcause at cycle %0d",cycle);
      if(golden.csr_mtval!==hierarchical.csr_mtval) $fatal(1,"hierarchy mismatch csr_mtval at cycle %0d",cycle);
      if(golden.csr_mcycle!==hierarchical.csr_mcycle) $fatal(1,"hierarchy mismatch csr_mcycle at cycle %0d",cycle);
      if(golden.csr_minstret!==hierarchical.csr_minstret) $fatal(1,"hierarchy mismatch csr_minstret at cycle %0d",cycle);
      if(golden.div_busy!==hierarchical.div_busy) $fatal(1,"hierarchy mismatch div_busy at cycle %0d",cycle);
      if(golden.div_cnt!==hierarchical.div_cnt) $fatal(1,"hierarchy mismatch div_cnt at cycle %0d",cycle);
      if(golden.div_dvd!==hierarchical.div_dvd) $fatal(1,"hierarchy mismatch div_dvd at cycle %0d",cycle);
      if(golden.div_dvs!==hierarchical.div_dvs) $fatal(1,"hierarchy mismatch div_dvs at cycle %0d",cycle);
      if(golden.div_rem!==hierarchical.div_rem) $fatal(1,"hierarchy mismatch div_rem at cycle %0d",cycle);
      if(golden.div_quot!==hierarchical.div_quot) $fatal(1,"hierarchy mismatch div_quot at cycle %0d",cycle);
      if(golden.div_rd!==hierarchical.div_rd) $fatal(1,"hierarchy mismatch div_rd at cycle %0d",cycle);
      if(golden.div_is_signed!==hierarchical.div_is_signed) $fatal(1,"hierarchy mismatch div_is_signed at cycle %0d",cycle);
      if(golden.div_is_rem!==hierarchical.div_is_rem) $fatal(1,"hierarchy mismatch div_is_rem at cycle %0d",cycle);
      if(golden.div_neg_q!==hierarchical.div_neg_q) $fatal(1,"hierarchy mismatch div_neg_q at cycle %0d",cycle);
      if(golden.div_neg_r!==hierarchical.div_neg_r) $fatal(1,"hierarchy mismatch div_neg_r at cycle %0d",cycle);
      if(golden.mul_busy!==hierarchical.mul_busy) $fatal(1,"hierarchy mismatch mul_busy at cycle %0d",cycle);
      if(golden.mul_cnt!==hierarchical.mul_cnt) $fatal(1,"hierarchy mismatch mul_cnt at cycle %0d",cycle);
      if(golden.mul_acc!==hierarchical.mul_acc) $fatal(1,"hierarchy mismatch mul_acc at cycle %0d",cycle);
      if(golden.mul_a!==hierarchical.mul_a) $fatal(1,"hierarchy mismatch mul_a at cycle %0d",cycle);
      if(golden.mul_b!==hierarchical.mul_b) $fatal(1,"hierarchy mismatch mul_b at cycle %0d",cycle);
      if(golden.mul_rd!==hierarchical.mul_rd) $fatal(1,"hierarchy mismatch mul_rd at cycle %0d",cycle);
      if(golden.mul_take_high!==hierarchical.mul_take_high) $fatal(1,"hierarchy mismatch mul_take_high at cycle %0d",cycle);
      if(golden.mul_neg!==hierarchical.mul_neg) $fatal(1,"hierarchy mismatch mul_neg at cycle %0d",cycle);
      if({golden_done,golden_uart_valid,golden_uart_data}!=={hierarchical_done,hierarchical_uart_valid,hierarchical_uart_data})
        $fatal(1,"hierarchy output mismatch");
    end
  endtask
  initial begin
    for(pass=0;pass<2;pass=pass+1) begin
      @(negedge clk);rst_n=0;
      repeat(2) begin @(posedge clk);#1;compare();end
      @(negedge clk);rst_n=1;
      for(cycle=0;cycle<24;cycle=cycle+1) begin @(posedge clk);#1;compare();end
      if(!golden_done || !hierarchical_done || hierarchical.x3!==30 || hierarchical.x4!==30)
        $fatal(1,"default RISC-V program failed");
    end
    $display("Full RISC-V hierarchy PASS: identical architectural and MUL/DIV/CSR state at every clock edge");
    $finish;
  end
endmodule
