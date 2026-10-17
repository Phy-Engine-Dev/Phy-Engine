module rv32i_rom(input [31:0] address,output reg [7:0] data);
  reg [31:0] word_value;
  always @* begin
    word_value=32'h00100073;
    case(address[31:2])
      30'd0: word_value=32'h00a00093;
      30'd1: word_value=32'h01400113;
      30'd2: word_value=32'h002081b3;
      30'd3: word_value=32'h00302023;
      30'd4: word_value=32'h00002203;
      30'd5: word_value=32'h01e00293;
      30'd6: word_value=32'h00520663;
      30'd7: word_value=32'h00000513;
      30'd8: word_value=32'h00100073;
      30'd9: word_value=32'h00100513;
      30'd10: word_value=32'h00100073;
      default: word_value=32'h00100073;
    endcase
    case(address[1:0])
      2'd0: data=word_value[7:0]; 2'd1: data=word_value[15:8];
      2'd2: data=word_value[23:16]; default: data=word_value[31:24];
    endcase
  end
endmodule
