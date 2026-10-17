`timescale 1ns/1ps
`include "rv32i_selfcheck_top.v"
module rv32i_selfcheck_tb;
  reg clk=0,rst_n=0;wire passed,failed,uv;wire [7:0] ud;integer cycles,uart_count=0;
  rv32i_selfcheck_top cpu(.clk(clk),.rst_n(rst_n),.passed(passed),.failed(failed),.uart_valid(uv),.uart_data(ud));
  always #5 clk=~clk;
  initial begin
    repeat(2) @(posedge clk);@(negedge clk);rst_n=1;cycles=0;
    while(!passed && !failed && cycles<100000) begin @(posedge clk);#1;cycles=cycles+1;if(uv) begin uart_count=uart_count+1;if(ud!==8'h41)$fatal(1,"UART data");end end
    if(!passed || failed || uart_count!=1) $fatal(1,"RV32I selfcheck failed or timed out at %0d cycles",cycles);
    $display("RV32I mapped fixture RTL PASS: self-checking ALU/shift/branch/jump/memory program, %0d cycles",cycles);$finish;
  end
endmodule
