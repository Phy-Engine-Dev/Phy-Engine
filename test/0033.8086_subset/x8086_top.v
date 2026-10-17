`include "x8086_alu16.v"
`include "x8086_regfile.v"
`include "x8086_decode.v"
`include "x8086_core.v"
`include "x8086_rom.v"

// Self-contained ROM demonstration. For an external 8-bit ROM, instantiate x8086_core instead.
module x8086_top(input clk, input rst_n, output halted, output faulted,
  output [3:0] fault_code, output [19:0] imem_addr,
  output [15:0] cs, ip, ax, cx, dx, bx, sp, bp, si, di,
  output cf, zf, sf, of, retired);
  wire [7:0] instruction_byte;
  x8086_rom rom(.address(imem_addr),.data(instruction_byte));
  x8086_core core(.clk(clk),.rst_n(rst_n),.imem_data(instruction_byte),.imem_addr(imem_addr),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),.cs(cs),.ip(ip),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di),
    .cf(cf),.zf(zf),.sf(sf),.of(of),.retired(retired));
endmodule
