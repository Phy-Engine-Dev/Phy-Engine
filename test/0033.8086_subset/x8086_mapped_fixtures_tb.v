`timescale 1ns/1ps
`include "x8086_mapped_programs.v"
module x8086_mapped_fixtures_tb;
  reg clk=0,rst_n=0;
  wire pass0; x8086_case0_top case0(.clk(clk),.rst_n(rst_n),.passed(pass0));
  wire pass1; x8086_case1_top case1(.clk(clk),.rst_n(rst_n),.passed(pass1));
  wire pass2; x8086_case2_top case2(.clk(clk),.rst_n(rst_n),.passed(pass2));
  wire pass3; x8086_case3_top case3(.clk(clk),.rst_n(rst_n),.passed(pass3));
  wire pass4; x8086_case4_top case4(.clk(clk),.rst_n(rst_n),.passed(pass4));
  wire pass5; x8086_case5_top case5(.clk(clk),.rst_n(rst_n),.passed(pass5));
  wire pass6; x8086_case6_top case6(.clk(clk),.rst_n(rst_n),.passed(pass6));
  wire pass7; x8086_case7_top case7(.clk(clk),.rst_n(rst_n),.passed(pass7));
  wire pass8; x8086_case8_top case8(.clk(clk),.rst_n(rst_n),.passed(pass8));
  wire pass9; x8086_case9_top case9(.clk(clk),.rst_n(rst_n),.passed(pass9));
  wire pass10; x8086_case10_top case10(.clk(clk),.rst_n(rst_n),.passed(pass10));
  wire pass11; x8086_case11_top case11(.clk(clk),.rst_n(rst_n),.passed(pass11));
  always #5 clk=~clk;
  initial begin repeat(2) @(posedge clk); @(negedge clk);rst_n=1; repeat(1024) @(posedge clk);#1;
    if(!(pass0 && pass1 && pass2 && pass3 && pass4 && pass5 && pass6 && pass7 && pass8 && pass9 && pass10 && pass11)) $fatal(1,"mapped fixture RTL selfcheck failed");
    $display("8086 mapped fixtures RTL PASS: 12 exact byte vectors and public output checks");$finish;
  end
endmodule
