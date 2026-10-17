`timescale 1ns/1ps
`include "rv32i_top.v"
module rv32i_compact_tb;
  reg clk=0,rst_n=0;
  reg [7:0] program_bytes[0:4095];
  reg [7:0] data_bytes[0:4095];
  wire [31:0] ia,da,pc;
  wire [7:0] id=program_bytes[ia[11:0]];
  wire [7:0] dr=da<4096 ? data_bytes[da[11:0]] : 8'd0;
  wire [7:0] dw;
  wire read_enable,write_enable,halted,faulted,done;
  wire [2:0] fault_code; wire [1:0] halt_reason;
  integer length,i,cycles,tests=0,uart_count=0;
  reg [7:0] uart_byte;
  reg [31:0] expected_auipc;
  rv32i_core cpu(.clk(clk),.rst_n(rst_n),.imem_data(id),.imem_addr(ia),.dmem_rdata(dr),
    .dmem_addr(da),.dmem_wdata(dw),.dmem_read(read_enable),.dmem_write(write_enable),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),.halt_reason(halt_reason),.done(done),.debug_pc(pc));
  wire demo_done,demo_halted,demo_faulted;
  reg [4:0] demo_debug_reg=0;reg [1:0] demo_debug_byte=0;
  wire [7:0] demo_debug_data;wire demo_debug_valid;
  rv32i_top demo(.clk(clk),.rst_n(rst_n),.done(demo_done),.halted(demo_halted),.faulted(demo_faulted),
    .debug_reg(demo_debug_reg),.debug_byte(demo_debug_byte),.debug_data(demo_debug_data),.debug_valid(demo_debug_valid));
  always #5 clk=~clk;
  always @(posedge clk) if(rst_n && write_enable) begin
    if(da<4096) data_bytes[da[11:0]]<=dw;
    if(da==32'h10000000) begin uart_count=uart_count+1; uart_byte=dw; end
  end
  function [31:0] r;
    input [6:0] f7;input [2:0] f3;input [4:0] rd,rs1,rs2;
    begin r={f7,rs2,rs1,f3,rd,7'h33}; end
  endfunction
  function [31:0] ii;
    input [6:0] op;input [2:0] f3;input [4:0] rd,rs1;input [31:0] imm;
    begin ii={imm[11:0],rs1,f3,rd,op}; end
  endfunction
  function [31:0] ss;
    input [2:0] f3;input [4:0] rs1,rs2;input [31:0] imm;
    begin ss={imm[11:5],rs2,rs1,f3,imm[4:0],7'h23}; end
  endfunction
  function [31:0] bb;
    input [2:0] f3;input [4:0] rs1,rs2;input [31:0] imm;
    begin bb={imm[12],imm[10:5],rs2,rs1,f3,imm[4:1],imm[11],7'h63}; end
  endfunction
  function [31:0] jj;
    input [4:0] rd;input [31:0] imm;
    begin jj={imm[20],imm[10:1],imm[11],imm[19:12],rd,7'h6f}; end
  endfunction
  task emit;
    input [31:0] word;
    begin
      program_bytes[length]=word[7:0];program_bytes[length+1]=word[15:8];
      program_bytes[length+2]=word[23:16];program_bytes[length+3]=word[31:24];length=length+4;
    end
  endtask
  task clear_program;
    begin
      @(negedge clk);rst_n=0;
      for(i=0;i<4096;i=i+1) begin program_bytes[i]=0;data_bytes[i]=0;end
      length=0;uart_count=0;uart_byte=0;
    end
  endtask
  task run_program;
    input expect_fault;input [2:0] code;input [1:0] reason;
    begin
      repeat(2) begin @(posedge clk);#1;end
      if(pc!==0 || done!==0 || halted || faulted) $fatal(1,"clocked reset contract");
      @(negedge clk);rst_n=1;cycles=0;
      while(!halted && !faulted && cycles<100000) begin @(posedge clk);#1;cycles=cycles+1;end
      if(cycles==100000) $fatal(1,"CPU execution exceeded budget, pc=%h",pc);
      if(expect_fault) begin
        if(!faulted || halted || fault_code!==code) $fatal(1,"fault contract: expected %d got %d",code,fault_code);
      end else if(!halted || faulted || halt_reason!==reason) $fatal(1,"valid program faulted, pc=%h code=%d",pc,fault_code);
      tests=tests+1;
    end
  endtask
  task expect_register;
    input [4:0] number;input [31:0] value;
    reg [31:0] actual;
    integer ring_slot;
    begin
      ring_slot=number-cpu.rf.front_index;
      if(ring_slot<0) ring_slot=ring_slot+31;
      actual=number==0 ? 32'd0 : cpu.rf.ring[ring_slot];
      if(actual!==value) $fatal(1,"x%0d=%h expected %h",number,actual,value);
    end
  endtask
  task check_demo_register;
    input [4:0] number;input [31:0] expected;
    integer byte_number,wait_cycles;
    reg [31:0] observed;
    begin
      demo_debug_reg=number;
      for(byte_number=0;byte_number<4;byte_number=byte_number+1) begin
        demo_debug_byte=byte_number;#1;wait_cycles=0;
        while(!demo_debug_valid && wait_cycles<64) begin @(posedge clk);#1;wait_cycles=wait_cycles+1;end
        if(!demo_debug_valid) $fatal(1,"debug scan timed out");
        observed[byte_number*8 +: 8]=demo_debug_data;
      end
      if(observed!==expected) $fatal(1,"debug scan x%0d=%h expected%h",number,observed,expected);
    end
  endtask
  task taken_branch;
    input [2:0] f3;input [4:0] rs1,rs2;
    begin emit(bb(f3,rs1,rs2,8));emit(32'hffffffff);end
  endtask
  task untaken_branch;
    input [2:0] f3;input [4:0] rs1,rs2;
    begin emit(bb(f3,rs1,rs2,8));emit(jj(0,8));emit(32'hffffffff);end
  endtask
  initial begin
    // Register/immediate ALU and every iterative shift; writes to x0 are ignored.
    clear_program();emit(ii(7'h13,0,0,0,9));emit(ii(7'h13,0,1,0,-8));emit(ii(7'h13,0,2,0,3));
    emit(r(0,0,3,1,2));emit(r(7'h20,0,4,1,2));emit(r(0,4,5,1,2));
    emit(r(0,6,6,1,2));emit(r(0,7,7,1,2));emit(r(0,2,8,1,2));emit(r(0,3,9,1,2));
    emit(ii(7'h13,0,11,1,2));emit(ii(7'h13,2,12,1,-7));emit(ii(7'h13,3,13,1,-7));
    emit(ii(7'h13,4,14,2,-1));emit(ii(7'h13,6,15,2,4));emit(ii(7'h13,7,16,1,15));
    emit(ii(7'h13,0,17,0,3));emit(r(0,1,18,2,17));emit(r(0,5,19,1,17));emit(r(7'h20,5,20,1,17));
    emit(ii(7'h13,1,21,2,2));emit(ii(7'h13,5,22,1,2));emit(ii(7'h13,5,23,1,32'h402));
    emit(ii(7'h13,1,24,2,0));emit(ii(7'h13,0,17,0,35));emit(r(0,1,25,2,17));
    emit({20'habcde,5'd26,7'h37});expected_auipc=length+4096;emit({20'd1,5'd27,7'h17});emit(32'h00100073);
    run_program(0,0,2);
    expect_register(0,0);expect_register(1,-8);expect_register(2,3);expect_register(3,-5);expect_register(4,-11);
    expect_register(5,-5);expect_register(6,-5);expect_register(7,0);expect_register(8,1);expect_register(9,0);
    expect_register(11,-6);expect_register(12,1);expect_register(13,1);expect_register(14,32'hfffffffc);
    expect_register(15,7);expect_register(16,8);expect_register(18,24);expect_register(19,32'h1fffffff);
    expect_register(20,32'hffffffff);expect_register(21,12);expect_register(22,32'h3ffffffe);
    expect_register(23,32'hfffffffe);expect_register(24,3);expect_register(25,24);
    expect_register(26,32'habcde000);expect_register(27,expected_auipc);
    if(!demo_done || !demo_halted || demo_faulted) $fatal(1,"functional internal ROM/RAM demo mismatch");
    check_demo_register(1,10);check_demo_register(2,20);check_demo_register(3,30);
    check_demo_register(4,30);check_demo_register(5,30);check_demo_register(10,1);

    // All six branch conditions, taken and not taken, plus a backward loop.
    clear_program();emit(ii(7'h13,0,1,0,-1));emit(ii(7'h13,0,2,0,1));emit(ii(7'h13,0,3,0,1));
    taken_branch(0,2,3);taken_branch(1,1,2);taken_branch(4,1,2);taken_branch(5,2,1);taken_branch(6,2,1);taken_branch(7,1,2);
    untaken_branch(0,1,2);untaken_branch(1,2,3);untaken_branch(4,2,1);untaken_branch(5,1,2);untaken_branch(6,1,2);untaken_branch(7,2,1);
    emit(32'h00000073);run_program(0,0,1);expect_register(1,-1);expect_register(2,1);
    clear_program();emit(ii(7'h13,0,1,0,3));emit(ii(7'h13,0,1,1,-1));emit(bb(1,1,0,-4));emit(32'h00000073);
    run_program(0,0,1);expect_register(1,0);

    // JAL and JALR link addresses; JALR clears target bit zero.
    clear_program();emit(ii(7'h13,0,1,0,20));emit(jj(5,8));emit(32'hffffffff);
    emit(ii(7'h67,0,6,1,1));emit(32'hffffffff);emit(ii(7'h13,0,7,0,42));emit(32'h00100073);
    run_program(0,0,2);expect_register(5,8);expect_register(6,16);expect_register(7,42);

    // Little-endian byte/half/word memory, sign extension, UART and fences.
    clear_program();emit({20'h89abd,5'd2,7'h37});emit(ii(7'h13,0,2,2,-529));emit(ss(2,0,2,0));
    emit(ii(7'h03,0,3,0,0));emit(ii(7'h03,4,4,0,0));emit(ii(7'h03,1,5,0,0));emit(ii(7'h03,5,6,0,0));emit(ii(7'h03,2,7,0,0));
    emit(ss(0,0,2,4));emit(ss(1,0,2,6));emit(ii(7'h03,0,8,0,4));emit(ii(7'h03,1,9,0,6));
    emit(ii(7'h03,4,11,0,1));emit(ii(7'h03,4,12,0,2));emit(ii(7'h03,4,13,0,3));
    emit({20'h10000,5'd14,7'h37});emit(ii(7'h13,0,15,0,65));emit(ss(0,14,15,0));
    emit(32'h0000000f);emit(32'h0000100f);emit(32'h00100073);run_program(0,0,2);
    expect_register(2,32'h89abcdef);expect_register(3,32'hffffffef);expect_register(4,32'hef);
    expect_register(5,32'hffffcdef);expect_register(6,32'hcdef);expect_register(7,32'h89abcdef);
    expect_register(8,32'hffffffef);expect_register(9,32'hffffcdef);expect_register(11,32'hcd);
    expect_register(12,32'hab);expect_register(13,32'h89);
    if(uart_count!=1 || uart_byte!==8'h41) $fatal(1,"UART byte interface mismatch");

    // Illegal instructions and alignment faults must stop instead of silently executing.
    clear_program();emit(32'hffffffff);run_program(1,1,0);
    clear_program();emit(r(7'd1,0,1,0,0));run_program(1,1,0); // RV32M deliberately unsupported.
    clear_program();emit(32'h305010f3);run_program(1,1,0); // CSR deliberately unsupported.
    clear_program();emit(ii(7'h03,1,1,0,1));run_program(1,3,0);
    clear_program();emit(ss(2,0,0,2));run_program(1,3,0);
    clear_program();emit(jj(5,2));run_program(1,3,0);
    repeat(8) begin @(posedge clk);#1;end
    if(!faulted || halted || write_enable || read_enable) $fatal(1,"fault must stop memory activity");
    $display("Compact RV32I behavioral PASS: %0d programs, shared datapath and byte buses",tests);
    $finish;
  end
endmodule
