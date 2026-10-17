`include "rv32i_regfile.v"
`include "rv32i_alu.v"
`include "rv32i_decode.v"
`include "rv32i_core.v"
`include "rv32i_rom.v"
`include "rv32i_memory.v"
module rv32i_top(input clk,input rst_n,output done,halted,faulted,output [2:0] fault_code,
  output [1:0] halt_reason,output uart_valid,output [7:0] uart_data,
  output [31:0] debug_pc,input [4:0] debug_reg,input [1:0] debug_byte,
  output [7:0] debug_data,output debug_valid,output retired);
  wire [31:0] ia,da; wire [7:0] id,dr,dw; wire read_enable,write_enable;
  rv32i_rom rom(.address(ia),.data(id));
  rv32i_memory #(.RAM_BYTES(4)) memory(.clk(clk),.rst_n(rst_n),.address(da),.wdata(dw),.we(write_enable),
    .rdata(dr),.uart_valid(uart_valid),.uart_data(uart_data));
  rv32i_core core(.clk(clk),.rst_n(rst_n),.imem_data(id),.imem_addr(ia),.dmem_rdata(dr),
    .dmem_addr(da),.dmem_wdata(dw),.dmem_read(read_enable),.dmem_write(write_enable),
    .halted(halted),.faulted(faulted),.fault_code(fault_code),.halt_reason(halt_reason),.done(done),
    .debug_pc(debug_pc),.debug_reg(debug_reg),.debug_byte(debug_byte),.debug_data(debug_data),.debug_valid(debug_valid),.retired(retired));
endmodule
