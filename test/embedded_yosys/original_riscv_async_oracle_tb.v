`timescale 1ns/1ps
`include "risc-v.v"

// Exercise the unchanged original CPU and ROM, including reset pulses after
// done=1. Timing is checked against the RTL rather than a compact replacement.
module original_riscv_async_oracle_tb;
  reg clk=0,rst_n=1;
  wire done,uart_valid;
  wire [7:0] uart_data;
  riscv_top dut(.*);
  integer file,phase=0,executions=0,i;
  string filename;
  task sample;
    input next_clk,next_reset;
    begin
      clk=next_clk;rst_n=next_reset;
      #10;
      $fwrite(file,"%0d %0d %0d %010b\n",phase,clk,rst_n,{done,uart_valid,uart_data});
      phase=phase+1;
    end
  endtask
  task require_reset;
    begin
      if({done,uart_valid,uart_data}!==10'b0)
        $fatal(1,"asynchronous reset failed with held clock at phase %0d",phase-1);
    end
  endtask
  task run_program;
    integer cycles;
    begin
      if(clk)sample(0,1);
      cycles=0;
      while(done!==1'b1 && cycles<16)begin
        sample(1,1);
        if(uart_valid!==1'b0 || uart_data!==8'b0)
          $fatal(1,"unchanged default ROM unexpectedly emitted UART");
        cycles=cycles+1;
        if(done!==1'b1)sample(0,1);
      end
      if(done!==1'b1)$fatal(1,"original CPU program failed to finish");
      executions=executions+1;
    end
  endtask
  initial begin
    if(!$value$plusargs("OUTPUT=%s",filename))$fatal(1,"missing OUTPUT oracle path");
    file=$fopen(filename,"w");if(!file)$fatal(1,"cannot create oracle");
    $fwrite(file,"{\"top\":\"riscv_top\",\"defined_after_phase\":3,\"inputs\":[\"clk\",\"rst_n\"],\"initial_inputs\":{\"clk\":0,\"rst_n\":1},\"outputs\":[[\"done\",1],[\"uart_valid\",1],[\"uart_data\",8]]}\n");
    // No prior reset: compare only output bits defined by the original RTL.
    sample(0,1);sample(1,1);sample(0,1);
    sample(0,0);require_reset();sample(0,1);require_reset();
    run_program();
    // Reset at a held-high clock must clear done before any further edge.
    sample(1,0);require_reset();sample(1,1);require_reset();
    sample(1,0);require_reset();sample(1,1);require_reset();
    run_program();
    // Repeat the completed program after a held-low reset with no clock edge.
    sample(0,1);sample(0,0);require_reset();sample(0,1);require_reset();
    for(i=0;i<3;i=i+1)begin
      sample(0,0);require_reset();sample(0,1);require_reset();
    end
    run_program();
    // Assertion at a rising edge: reset wins. Release at a rising edge:
    // the first instruction executes, without an extra reset-only cycle.
    sample(0,1);sample(1,0);require_reset();sample(0,0);require_reset();
    sample(1,1);sample(0,1);run_program();
    // A falling edge coincident with release is inactive for this CPU.
    sample(1,0);require_reset();sample(0,1);require_reset();run_program();
    for(i=0;i<3;i=i+1)begin sample(0,1);sample(1,1);end
    if(executions!=5)$fatal(1,"missing reset/restart coverage");
    $fclose(file);
    $display("Original RISC-V asynchronous oracle PASS: %0d phases, %0d completed executions",phase,executions);
    $finish;
  end
endmodule
