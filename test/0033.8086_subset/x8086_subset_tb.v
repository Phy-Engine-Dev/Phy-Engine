`timescale 1ns/1ps
`include "x8086_top.v"
module x8086_subset_tb;
  reg clk=0, rst_n=0;
  reg [7:0] memory [0:1023];
  wire [19:0] address;
  wire [7:0] data = memory[address[9:0]];
  wire halted, faulted, cf, zf, sf, of;
  wire [3:0] fault_code;
  wire [15:0] cs, ip, ax, cx, dx, bx, sp, bp, si, di;
  integer length, i, cycles, tests=0;
  x8086_core cpu(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),.cs(cs),.ip(ip),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),
    .cf(cf),.zf(zf),.sf(sf),.of(of));
  wire demo_halted, demo_faulted;
  wire [15:0] demo_ax, demo_cx, demo_bx;
  x8086_top demo(.clk(clk),.rst_n(rst_n),.halted(demo_halted),.faulted(demo_faulted),
    .ax(demo_ax),.cx(demo_cx),.bx(demo_bx));
  wire [19:0] configured_address;
  wire [15:0] configured_cs, configured_ip;
  x8086_core #(.RESET_CS(16'h1234),.RESET_IP(16'h5678)) configured(
    .clk(clk),.rst_n(rst_n),.imem_data(8'hf4),.imem_addr(configured_address),
    .cs(configured_cs),.ip(configured_ip));
  always #5 clk=~clk;
  task clear_program;
    begin
      @(negedge clk); rst_n=0;
      for(i=0;i<1024;i=i+1) memory[i]=8'hf4;
      length=0;
    end
  endtask
  task emit;
    input [7:0] byte_value;
    begin memory[length]=byte_value; length=length+1; end
  endtask
  task word_value;
    input [15:0] value;
    begin emit(value[7:0]); emit(value[15:8]); end
  endtask
  task mov_immediate;
    input [2:0] reg_number; input [15:0] value;
    begin emit(8'hb8+reg_number); word_value(value); end
  endtask
  task run_program;
    input expect_fault; input [3:0] expected_code;
    begin
      repeat(2) begin @(posedge clk); #1; end
      if(configured_cs!==16'h1234 || configured_ip!==16'h5678 || configured_address!==20'h179b8)
        $fatal(1,"configured CS:IP physical address mismatch");
      @(negedge clk); rst_n=1;
      cycles=0;
      while(!halted && !faulted && cycles<1024) begin @(posedge clk); #1; cycles=cycles+1; end
      if(cycles==1024) $fatal(1,"CPU did not terminate");
      if(expect_fault) begin
        if(!faulted || halted || fault_code!==expected_code) $fatal(1,"fault contract mismatch: code=%d",fault_code);
      end else if(!halted || faulted) $fatal(1,"valid program faulted, code=%d ip=%h",fault_code,ip);
      tests=tests+1;
    end
  endtask
  task flags;
    input c,z,s,o;
    begin if(cf!==c || zf!==z || sf!==s || of!==o)
      $fatal(1,"flag mismatch C/Z/S/O=%b%b%b%b expected %b%b%b%b",cf,zf,sf,of,c,z,s,o); end
  endtask
  initial begin
    // All eight architectural registers; both MOV directions; every register ALU family.
    clear_program();
    mov_immediate(0,16'h1234); mov_immediate(1,16'h0010); mov_immediate(2,16'hffff); mov_immediate(3,16'habcd);
    mov_immediate(4,16'h0002); mov_immediate(5,16'h0003); mov_immediate(6,16'h0004); mov_immediate(7,16'h0005);
    emit(8'h89); emit(8'hc7); // MOV DI,AX
    emit(8'h8b); emit(8'heb); // MOV BP,BX
    emit(8'h01); emit(8'hc8); emit(8'h03); emit(8'hcc);
    emit(8'h29); emit(8'hc8); emit(8'h2b); emit(8'hcc);
    emit(8'h21); emit(8'hc2); emit(8'h0b); emit(8'hd4); emit(8'h31); emit(8'hc2);
    emit(8'h39); emit(8'he1); emit(8'h3b); emit(8'he4);
    emit(8'h75); emit(8'h01); emit(8'hf4); emit(8'hff);
    run_program(0,0);
    if(ax!==16'h1232 || cx!==16'h0010 || dx!==0 || bx!==16'habcd || sp!==2 || bp!==16'habcd || si!==4 || di!==16'h1234)
      $fatal(1,"register/ModRM instruction mismatch");
    flags(0,1,0,0);
    if(!demo_halted || demo_faulted || demo_ax!==30 || demo_cx!==20 || demo_bx!==30)
      $fatal(1,"self-contained default ROM program failed");

    // ADD carry and INC/DEC carry preservation, on both AX and another register.
    clear_program(); mov_immediate(0,16'hffff); emit(8'h05); word_value(1);
    emit(8'h40); emit(8'h48); mov_immediate(3,16'hffff); emit(8'h43); emit(8'h4b); emit(8'hf4);
    run_program(0,0); if(ax!==0 || bx!==16'hffff) $fatal(1,"INC/DEC data mismatch"); flags(1,0,1,0);
    clear_program(); mov_immediate(0,16'h7fff); emit(8'h05); word_value(1); emit(8'hf4);
    run_program(0,0); if(ax!==16'h8000) $fatal(1,"ADD overflow result"); flags(0,0,1,1);
    clear_program(); mov_immediate(0,16'h8000); emit(8'h2d); word_value(1); emit(8'hf4);
    run_program(0,0); if(ax!==16'h7fff) $fatal(1,"SUB overflow result"); flags(0,0,0,1);
    clear_program(); mov_immediate(0,0); emit(8'h2d); word_value(1); emit(8'hf4);
    run_program(0,0); if(ax!==16'hffff) $fatal(1,"SUB borrow result"); flags(1,0,1,0);

    // Accumulator-immediate logic and CMP (which must not write AX).
    clear_program(); mov_immediate(0,16'h55aa); emit(8'h25); word_value(16'h0f0f);
    emit(8'h0d); word_value(16'ha000); emit(8'h35); word_value(16'hffff);
    emit(8'h3d); word_value(16'h5af5); emit(8'hf4);
    run_program(0,0); if(ax!==16'h5af5) $fatal(1,"accumulator logic/CMP mismatch"); flags(0,1,0,0);

    // Group 81/83: /0 ADD,/1 OR,/4 AND,/5 SUB,/6 XOR,/7 CMP, including signed imm8.
    clear_program(); mov_immediate(0,1);
    emit(8'h81); emit(8'hc0); word_value(16'h1234);
    emit(8'h81); emit(8'hc8); word_value(16'hf000);
    emit(8'h81); emit(8'he0); word_value(16'h0fff);
    emit(8'h81); emit(8'he8); word_value(16'h0035);
    emit(8'h81); emit(8'hf0); word_value(16'h0200);
    emit(8'h81); emit(8'hf8); word_value(0);
    emit(8'h83); emit(8'hc0); emit(8'hff);
    emit(8'h83); emit(8'he8); emit(8'hff);
    emit(8'h83); emit(8'hc8); emit(8'hff);
    emit(8'h83); emit(8'he0); emit(8'h0f);
    emit(8'h83); emit(8'hf0); emit(8'h07);
    emit(8'h83); emit(8'hf8); emit(8'h0f); emit(8'hf4);
    run_program(0,0); if(ax!==8) $fatal(1,"group 81/83 mismatch"); flags(1,0,1,0);

    // Taken backward JNZ, taken JZ, short and near JMP. Unreachable bytes are illegal.
    clear_program(); mov_immediate(0,3); emit(8'h48); emit(8'h75); emit(8'hfd);
    emit(8'h74); emit(8'h01); emit(8'hff);
    emit(8'heb); emit(8'h01); emit(8'hff);
    emit(8'he9); word_value(1); emit(8'hff); mov_immediate(3,16'h1234); emit(8'hf4);
    run_program(0,0); if(ax!==0 || bx!==16'h1234) $fatal(1,"relative branch mismatch"); flags(0,1,0,0);
    clear_program(); mov_immediate(0,1); emit(8'h3d); word_value(0);
    emit(8'h74); emit(8'h02); emit(8'heb); emit(8'h01); emit(8'hff); emit(8'hf4);
    run_program(0,0); if(ax!==1) $fatal(1,"not-taken JZ mismatch"); flags(0,0,0,0);

    // Unsupported instructions fault instead of interpreting memory as a register operand.
    clear_program(); emit(8'hff); run_program(1,1);
    clear_program(); emit(8'h89); emit(8'h00); run_program(1,2);
    clear_program(); emit(8'h81); emit(8'hd0); word_value(1); run_program(1,3);
    repeat(8) begin @(posedge clk); #1; end
    if(!faulted || halted || ax!==0) $fatal(1,"fault must be sticky and inhibit writes");
    $display("8086 subset behavioral PASS: %0d programs, actual instruction encodings and flags",tests);
    $finish;
  end
endmodule
