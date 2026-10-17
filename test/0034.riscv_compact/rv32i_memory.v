// Configurable data RAM (default two words), and byte UART at 0x10000000.
// RAM contents are not reset; the ROM demonstration stores before loading.
module rv32i_memory #(parameter integer RAM_BYTES=8)
 (input clk,input rst_n,input [31:0] address,input [7:0] wdata,
  input we,output [7:0] rdata,output reg uart_valid,output reg [7:0] uart_data);
  localparam integer ADDRESS_BITS=RAM_BYTES<=1 ? 1 : $clog2(RAM_BYTES);
  reg [7:0] ram [0:RAM_BYTES-1];
  assign rdata=address<RAM_BYTES ? ram[address[ADDRESS_BITS-1:0]] : 8'd0;
  always @(posedge clk) begin
    if(!rst_n) begin uart_valid<=0; uart_data<=0; end
    else begin
      uart_valid<=0;
      if(we) begin
        if(address<RAM_BYTES) ram[address[ADDRESS_BITS-1:0]]<=wdata;
        if(address==32'h10000000) begin uart_valid<=1; uart_data<=wdata; end
      end
    end
  end
endmodule
