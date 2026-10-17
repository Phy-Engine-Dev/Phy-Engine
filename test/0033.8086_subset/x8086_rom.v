module x8086_rom(input [19:0] address, output reg [7:0] data);
  always @* begin
    data=8'hf4;
    case (address)
      20'd0: data=8'hb8;
      20'd1: data=8'h0a;
      20'd2: data=8'h00;
      20'd3: data=8'hb9;
      20'd4: data=8'h14;
      20'd5: data=8'h00;
      20'd6: data=8'h01;
      20'd7: data=8'hc8;
      20'd8: data=8'h89;
      20'd9: data=8'hc3;
      20'd10: data=8'h3d;
      20'd11: data=8'h1e;
      20'd12: data=8'h00;
      20'd13: data=8'h75;
      20'd14: data=8'h01;
      20'd15: data=8'hf4;
      20'd16: data=8'hff;
      default: data=8'hf4;
    endcase
  end
endmodule
