// Register encoding: AX,CX,DX,BX,SP,BP,SI,DI = 0..7.
module x8086_regfile(input clk, input rst_n, input we, input [2:0] waddr,
                     input [15:0] wdata, input [2:0] raddr_a, input [2:0] raddr_b,
                     output [15:0] rdata_a, output [15:0] rdata_b,
                     output [15:0] ax, cx, dx, bx, sp, bp, si, di);
  reg [15:0] registers [0:7];
  integer i;
  always @(posedge clk) begin
    if (!rst_n) begin
      for (i=0; i<8; i=i+1) registers[i] <= 16'd0;
    end else if (we) registers[waddr] <= wdata;
  end
  assign rdata_a = registers[raddr_a];
  assign rdata_b = registers[raddr_b];
  assign ax=registers[0]; assign cx=registers[1]; assign dx=registers[2]; assign bx=registers[3];
  assign sp=registers[4]; assign bp=registers[5]; assign si=registers[6]; assign di=registers[7];
endmodule
