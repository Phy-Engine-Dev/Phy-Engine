// Shared 16-bit ALU for the supported 8086 instructions.
module x8086_alu16(input [2:0] op, input [15:0] a, input [15:0] b,
                   output reg [15:0] result, output reg cf, output zf,
                   output sf, output reg of);
  reg [16:0] wide;
  always @* begin
    result = b; wide = 17'd0; cf = 1'b0; of = 1'b0;
    case (op)
      3'd0: begin
        wide = {1'b0,a} + {1'b0,b}; result = wide[15:0]; cf = wide[16];
        of = (~(a[15] ^ b[15])) & (a[15] ^ result[15]);
      end
      3'd1: begin
        wide = {1'b0,a} - {1'b0,b}; result = wide[15:0]; cf = wide[16];
        of = (a[15] ^ b[15]) & (a[15] ^ result[15]);
      end
      3'd2: result = a & b;
      3'd3: result = a | b;
      3'd4: result = a ^ b;
      default: result = b; // MOV
    endcase
  end
  assign zf = (result == 16'd0);
  assign sf = result[15];
endmodule
