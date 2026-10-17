`include "x8086_top.v"
// Independent mapped-CPU fixtures. Select one case top; unrelated cases are removed by hierarchy.
module x8086_program_rom #(parameter PROGRAM=0)(input [19:0] address,output reg [7:0] data);
  always @* begin
    data=8'hf4;
    case(PROGRAM)
      0: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h34;
        20'd2: data=8'h12;
        20'd3: data=8'hb9;
        20'd4: data=8'h10;
        20'd5: data=8'h00;
        20'd6: data=8'hba;
        20'd7: data=8'hff;
        20'd8: data=8'hff;
        20'd9: data=8'hbb;
        20'd10: data=8'hcd;
        20'd11: data=8'hab;
        20'd12: data=8'hbc;
        20'd13: data=8'h02;
        20'd14: data=8'h00;
        20'd15: data=8'hbd;
        20'd16: data=8'h03;
        20'd17: data=8'h00;
        20'd18: data=8'hbe;
        20'd19: data=8'h04;
        20'd20: data=8'h00;
        20'd21: data=8'hbf;
        20'd22: data=8'h05;
        20'd23: data=8'h00;
        20'd24: data=8'h89;
        20'd25: data=8'hc7;
        20'd26: data=8'h8b;
        20'd27: data=8'heb;
        20'd28: data=8'h01;
        20'd29: data=8'hc8;
        20'd30: data=8'h03;
        20'd31: data=8'hcc;
        20'd32: data=8'h29;
        20'd33: data=8'hc8;
        20'd34: data=8'h2b;
        20'd35: data=8'hcc;
        20'd36: data=8'h21;
        20'd37: data=8'hc2;
        20'd38: data=8'h0b;
        20'd39: data=8'hd4;
        20'd40: data=8'h31;
        20'd41: data=8'hc2;
        20'd42: data=8'h39;
        20'd43: data=8'he1;
        20'd44: data=8'h3b;
        20'd45: data=8'he4;
        20'd46: data=8'h75;
        20'd47: data=8'h01;
        20'd48: data=8'hf4;
        20'd49: data=8'hff;
        default: data=8'hf4;
      endcase
      1: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'hff;
        20'd2: data=8'hff;
        20'd3: data=8'h05;
        20'd4: data=8'h01;
        20'd5: data=8'h00;
        20'd6: data=8'h40;
        20'd7: data=8'h48;
        20'd8: data=8'hbb;
        20'd9: data=8'hff;
        20'd10: data=8'hff;
        20'd11: data=8'h43;
        20'd12: data=8'h4b;
        20'd13: data=8'hf4;
        default: data=8'hf4;
      endcase
      2: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'hff;
        20'd2: data=8'h7f;
        20'd3: data=8'h05;
        20'd4: data=8'h01;
        20'd5: data=8'h00;
        20'd6: data=8'hf4;
        default: data=8'hf4;
      endcase
      3: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h00;
        20'd2: data=8'h80;
        20'd3: data=8'h2d;
        20'd4: data=8'h01;
        20'd5: data=8'h00;
        20'd6: data=8'hf4;
        default: data=8'hf4;
      endcase
      4: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h00;
        20'd2: data=8'h00;
        20'd3: data=8'h2d;
        20'd4: data=8'h01;
        20'd5: data=8'h00;
        20'd6: data=8'hf4;
        default: data=8'hf4;
      endcase
      5: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'haa;
        20'd2: data=8'h55;
        20'd3: data=8'h25;
        20'd4: data=8'h0f;
        20'd5: data=8'h0f;
        20'd6: data=8'h0d;
        20'd7: data=8'h00;
        20'd8: data=8'ha0;
        20'd9: data=8'h35;
        20'd10: data=8'hff;
        20'd11: data=8'hff;
        20'd12: data=8'h3d;
        20'd13: data=8'hf5;
        20'd14: data=8'h5a;
        20'd15: data=8'hf4;
        default: data=8'hf4;
      endcase
      6: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h01;
        20'd2: data=8'h00;
        20'd3: data=8'h81;
        20'd4: data=8'hc0;
        20'd5: data=8'h34;
        20'd6: data=8'h12;
        20'd7: data=8'h81;
        20'd8: data=8'hc8;
        20'd9: data=8'h00;
        20'd10: data=8'hf0;
        20'd11: data=8'h81;
        20'd12: data=8'he0;
        20'd13: data=8'hff;
        20'd14: data=8'h0f;
        20'd15: data=8'h81;
        20'd16: data=8'he8;
        20'd17: data=8'h35;
        20'd18: data=8'h00;
        20'd19: data=8'h81;
        20'd20: data=8'hf0;
        20'd21: data=8'h00;
        20'd22: data=8'h02;
        20'd23: data=8'h81;
        20'd24: data=8'hf8;
        20'd25: data=8'h00;
        20'd26: data=8'h00;
        20'd27: data=8'h83;
        20'd28: data=8'hc0;
        20'd29: data=8'hff;
        20'd30: data=8'h83;
        20'd31: data=8'he8;
        20'd32: data=8'hff;
        20'd33: data=8'h83;
        20'd34: data=8'hc8;
        20'd35: data=8'hff;
        20'd36: data=8'h83;
        20'd37: data=8'he0;
        20'd38: data=8'h0f;
        20'd39: data=8'h83;
        20'd40: data=8'hf0;
        20'd41: data=8'h07;
        20'd42: data=8'h83;
        20'd43: data=8'hf8;
        20'd44: data=8'h0f;
        20'd45: data=8'hf4;
        default: data=8'hf4;
      endcase
      7: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h03;
        20'd2: data=8'h00;
        20'd3: data=8'h48;
        20'd4: data=8'h75;
        20'd5: data=8'hfd;
        20'd6: data=8'h74;
        20'd7: data=8'h01;
        20'd8: data=8'hff;
        20'd9: data=8'heb;
        20'd10: data=8'h01;
        20'd11: data=8'hff;
        20'd12: data=8'he9;
        20'd13: data=8'h01;
        20'd14: data=8'h00;
        20'd15: data=8'hff;
        20'd16: data=8'hbb;
        20'd17: data=8'h34;
        20'd18: data=8'h12;
        20'd19: data=8'hf4;
        default: data=8'hf4;
      endcase
      8: case(address)
        20'd0: data=8'hb8;
        20'd1: data=8'h01;
        20'd2: data=8'h00;
        20'd3: data=8'h3d;
        20'd4: data=8'h00;
        20'd5: data=8'h00;
        20'd6: data=8'h74;
        20'd7: data=8'h02;
        20'd8: data=8'heb;
        20'd9: data=8'h01;
        20'd10: data=8'hff;
        20'd11: data=8'hf4;
        default: data=8'hf4;
      endcase
      9: case(address)
        20'd0: data=8'hff;
        default: data=8'hf4;
      endcase
      10: case(address)
        20'd0: data=8'h89;
        20'd1: data=8'h00;
        default: data=8'hf4;
      endcase
      11: case(address)
        20'd0: data=8'h81;
        20'd1: data=8'hd0;
        20'd2: data=8'h01;
        20'd3: data=8'h00;
        default: data=8'hf4;
      endcase
      default: data=8'hf4;
    endcase
  end
endmodule
module x8086_case0_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(0)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd4658) && (cx==16'd16) && (dx==16'd0) && (bx==16'd43981) && (sp==16'd2) && (bp==16'd43981) && (si==16'd4) && (di==16'd4660) && (cf==1'd0) && (zf==1'd1) && (sf==1'd0) && (of==1'd0);
endmodule
module x8086_case1_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(1)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd0) && (bx==16'd65535) && (cf==1'd1) && (zf==1'd0) && (sf==1'd1) && (of==1'd0);
endmodule
module x8086_case2_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(2)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd32768) && (cf==1'd0) && (zf==1'd0) && (sf==1'd1) && (of==1'd1);
endmodule
module x8086_case3_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(3)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd32767) && (cf==1'd0) && (zf==1'd0) && (sf==1'd0) && (of==1'd1);
endmodule
module x8086_case4_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(4)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd65535) && (cf==1'd1) && (zf==1'd0) && (sf==1'd1) && (of==1'd0);
endmodule
module x8086_case5_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(5)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd23285) && (cf==1'd0) && (zf==1'd1) && (sf==1'd0) && (of==1'd0);
endmodule
module x8086_case6_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(6)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd8) && (cf==1'd1) && (zf==1'd0) && (sf==1'd1) && (of==1'd0);
endmodule
module x8086_case7_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(7)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd0) && (bx==16'd4660) && (cf==1'd0) && (zf==1'd1) && (sf==1'd0) && (of==1'd0);
endmodule
module x8086_case8_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(8)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd1) && (faulted==1'd0) && (fault_code==4'd0) && (ax==16'd1) && (cf==1'd0) && (zf==1'd0) && (sf==1'd0) && (of==1'd0);
endmodule
module x8086_case9_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(9)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd0) && (faulted==1'd1) && (fault_code==4'd1);
endmodule
module x8086_case10_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(10)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd0) && (faulted==1'd1) && (fault_code==4'd2);
endmodule
module x8086_case11_top(input clk,input rst_n,output passed,halted,faulted,
  output [3:0] fault_code,output [15:0] ax,cx,dx,bx,sp,bp,si,di,output cf,zf,sf,of);
  wire [19:0] address;wire [7:0] data;
  x8086_program_rom #(.PROGRAM(11)) rom(.address(address),.data(data));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(data),.imem_addr(address),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),.cf(cf),.zf(zf),.sf(sf),.of(of));
  assign passed=(halted==1'd0) && (faulted==1'd1) && (fault_code==4'd3) && (ax==16'd0);
endmodule
