`timescale 1ns/1ps
`include "rv32i_alu.v"

// Independent 32-bit arithmetic oracle for the reused scalar datapath.
module rv32i_scalar_alu_tb;
  reg clk=0,rst_n=0,start=0,consume=0;
  reg [2:0] op=0;
  reg [31:0] a=0,b=0;
  wire [31:0] result;
  wire equal,signed_less,unsigned_less,busy,done;
  reg [31:0] boundaries[0:6];
  reg [31:0] random_a,random_b;
  integer operation,ai,bi,sample,checks=0,seed=32'h326a19d3;
  rv32i_alu alu(.clk(clk),.rst_n(rst_n),.start(start),.consume(consume),
    .op(op),.a(a),.b(b),.result(result),.equal(equal),
    .signed_less(signed_less),.unsigned_less(unsigned_less),.busy(busy),.done(done));
  always #5 clk=~clk;

  task check_operation;
    input [2:0] operation_code;
    input [31:0] lhs,rhs;
    reg [31:0] expected;
    integer cycles,stall;
    begin
      case(operation_code)
        0:expected=lhs+rhs;
        1:expected=lhs-rhs;
        2:expected=lhs^rhs;
        3:expected=lhs|rhs;
        4:expected=lhs&rhs;
        5:expected=$signed(lhs)<$signed(rhs);
        6:expected=lhs<rhs;
        7:expected=rhs;
      endcase
      @(negedge clk);a=lhs;b=rhs;op=operation_code;start=1;
      @(posedge clk);#1;
      if(!busy || done) $fatal(1,"ALU did not accept a fresh operation");
      @(negedge clk);start=0;cycles=0;
      while(!done && cycles<33) begin @(posedge clk);#1;cycles=cycles+1;end
      if(cycles!=32 || busy || !done) $fatal(1,"scalar ALU latency changed: %0d",cycles);
      if(result!==expected || equal!==(lhs==rhs))
        $fatal(1,"ALU op%0d(%h,%h)=%h, expected %h",operation_code,lhs,rhs,result,expected);
      if(operation_code==1 || operation_code==5 || operation_code==6)
        if(signed_less!==($signed(lhs)<$signed(rhs)) || unsigned_less!==(lhs<rhs))
          $fatal(1,"signed/unsigned comparison mismatch for %h,%h",lhs,rhs);
      // A completed value must survive a register-ring write stall, including
      // an attempted restart while its result has not been consumed.
      @(negedge clk);start=1;
      for(stall=0;stall<5;stall=stall+1) begin
        @(posedge clk);#1;
        if(!done || busy || result!==expected) $fatal(1,"pending result changed during commit wait");
      end
      @(negedge clk);start=0;consume=1;
      @(posedge clk);#1;
      if(done || busy) $fatal(1,"completed operation was not consumed");
      @(negedge clk);consume=0;
      checks=checks+1;
    end
  endtask

  initial begin
    boundaries[0]=0;boundaries[1]=1;boundaries[2]=32'hffffffff;
    boundaries[3]=32'h7fffffff;boundaries[4]=32'h80000000;
    boundaries[5]=32'h55555555;boundaries[6]=32'haaaaaaaa;
    repeat(2) begin @(posedge clk);#1;end
    @(negedge clk);rst_n=1;
    for(operation=0;operation<8;operation=operation+1)
      for(ai=0;ai<7;ai=ai+1)
        for(bi=0;bi<7;bi=bi+1)
          check_operation(operation,boundaries[ai],boundaries[bi]);
    for(sample=0;sample<128;sample=sample+1) begin
      random_a=$random(seed);random_b=$random(seed);
      for(operation=0;operation<8;operation=operation+1)
        check_operation(operation,random_a,random_b);
    end
    // A clocked reset cancels an operation midway, and the next operation must
    // start with fresh carry/equality state rather than the abandoned state.
    @(negedge clk);a=32'hffffffff;b=1;op=0;start=1;
    @(posedge clk);#1;
    @(negedge clk);start=0;
    repeat(9) begin @(posedge clk);#1;end
    @(negedge clk);rst_n=0;
    @(posedge clk);#1;
    if(busy || done) $fatal(1,"clocked reset did not cancel partial operation");
    @(negedge clk);rst_n=1;
    check_operation(1,0,1);
    $display("Scalar RV32I ALU oracle PASS: %0d operations, boundaries, stalls and reset",checks);
    $finish;
  end
endmodule
