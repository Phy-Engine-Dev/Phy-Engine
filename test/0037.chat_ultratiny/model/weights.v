module tiny_weights_pair(input wire [7:0] pair_address,
output wire signed [2:0] weight_even,weight_odd);
reg [5:0] packed_weights;
assign weight_even=packed_weights[2:0];
assign weight_odd=packed_weights[5:3];
reg low_valid;
always @* begin low_valid=0;case(pair_address[1:0])
2'd0,2'd1,2'd2,2'd3:low_valid=1;
default:begin end endcase end
reg pattern_0;
always @* begin pattern_0=0;case(pair_address[1:0])
2'd1,2'd2:pattern_0=1;
default:begin end endcase end
reg pattern_1;
always @* begin pattern_1=0;case(pair_address[1:0])
2'd2:pattern_1=1;
default:begin end endcase end
reg pattern_2;
always @* begin pattern_2=0;case(pair_address[1:0])
2'd0,2'd1,2'd2:pattern_2=1;
default:begin end endcase end
reg pattern_3;
always @* begin pattern_3=0;case(pair_address[1:0])
2'd0,2'd2:pattern_3=1;
default:begin end endcase end
reg pattern_4;
always @* begin pattern_4=0;case(pair_address[1:0])
2'd0,2'd1:pattern_4=1;
default:begin end endcase end
reg pattern_5;
always @* begin pattern_5=0;case(pair_address[1:0])
2'd1:pattern_5=1;
default:begin end endcase end
reg pattern_6;
always @* begin pattern_6=0;case(pair_address[1:0])
2'd0:pattern_6=1;
default:begin end endcase end
always @* begin packed_weights[0]=0;case(pair_address[7:2])
6'd0,6'd4,6'd24,6'd27,6'd36:packed_weights[0]=(low_valid && ~pattern_0);
6'd1,6'd13,6'd32:packed_weights[0]=pattern_1;
6'd2,6'd12,6'd15,6'd33,6'd38,6'd39:packed_weights[0]=pattern_2;
6'd3,6'd6:packed_weights[0]=(low_valid && ~pattern_3);
6'd5,6'd31:packed_weights[0]=(low_valid && ~pattern_4);
6'd7,6'd10,6'd17,6'd19:packed_weights[0]=(low_valid && ~pattern_1);
6'd8,6'd25,6'd35:packed_weights[0]=(low_valid && ~1'b0);
6'd9,6'd34:packed_weights[0]=pattern_4;
6'd11:packed_weights[0]=pattern_5;
6'd14,6'd21:packed_weights[0]=(low_valid && ~pattern_2);
6'd16,6'd22,6'd26,6'd37:packed_weights[0]=(low_valid && ~pattern_5);
6'd23:packed_weights[0]=pattern_0;
6'd28,6'd29,6'd30,6'd40:packed_weights[0]=pattern_6;
default:begin end endcase end
always @* begin packed_weights[1]=0;case(pair_address[7:2])
6'd0,6'd17,6'd18,6'd28,6'd29:packed_weights[1]=pattern_6;
6'd1,6'd11,6'd12,6'd23:packed_weights[1]=pattern_0;
6'd2,6'd4,6'd38:packed_weights[1]=pattern_4;
6'd3,6'd14:packed_weights[1]=(low_valid && ~pattern_3);
6'd5:packed_weights[1]=(low_valid && ~pattern_2);
6'd6:packed_weights[1]=(low_valid && ~pattern_6);
6'd7,6'd19,6'd34:packed_weights[1]=(low_valid && ~pattern_1);
6'd8,6'd9,6'd35,6'd36:packed_weights[1]=(low_valid && ~1'b0);
6'd10,6'd24:packed_weights[1]=(low_valid && ~pattern_0);
6'd15,6'd27,6'd31,6'd32:packed_weights[1]=(low_valid && ~pattern_4);
6'd16,6'd39:packed_weights[1]=pattern_2;
6'd22,6'd30:packed_weights[1]=(low_valid && ~pattern_5);
6'd25:packed_weights[1]=pattern_1;
6'd26:packed_weights[1]=pattern_3;
6'd33,6'd37:packed_weights[1]=pattern_5;
default:begin end endcase end
always @* begin packed_weights[2]=0;case(pair_address[7:2])
6'd0,6'd18,6'd29:packed_weights[2]=(low_valid && ~pattern_6);
6'd1:packed_weights[2]=pattern_4;
6'd2,6'd8,6'd14,6'd16,6'd19,6'd37:packed_weights[2]=pattern_1;
6'd3,6'd6,6'd12,6'd34:packed_weights[2]=pattern_3;
6'd4,6'd22,6'd26,6'd33:packed_weights[2]=(low_valid && ~pattern_3);
6'd5,6'd15,6'd35,6'd39:packed_weights[2]=pattern_2;
6'd9,6'd28:packed_weights[2]=(low_valid && ~pattern_4);
6'd10,6'd24:packed_weights[2]=pattern_0;
6'd11:packed_weights[2]=(low_valid && ~pattern_0);
6'd13,6'd20:packed_weights[2]=(low_valid && ~pattern_1);
6'd17,6'd38:packed_weights[2]=(low_valid && ~pattern_5);
6'd21:packed_weights[2]=(low_valid && ~1'b0);
6'd23,6'd25,6'd32:packed_weights[2]=(low_valid && ~pattern_2);
6'd27,6'd30:packed_weights[2]=pattern_5;
default:begin end endcase end
always @* begin packed_weights[3]=0;case(pair_address[7:2])
6'd0,6'd14,6'd24:packed_weights[3]=(low_valid && ~pattern_5);
6'd1,6'd22,6'd25:packed_weights[3]=(low_valid && ~1'b0);
6'd2,6'd13,6'd27,6'd36:packed_weights[3]=(low_valid && ~pattern_4);
6'd3,6'd7,6'd8,6'd21,6'd29,6'd30:packed_weights[3]=pattern_2;
6'd4,6'd33,6'd37:packed_weights[3]=(low_valid && ~pattern_2);
6'd5:packed_weights[3]=(low_valid && ~pattern_0);
6'd6,6'd23,6'd31:packed_weights[3]=pattern_1;
6'd9,6'd10,6'd16,6'd34:packed_weights[3]=pattern_3;
6'd11,6'd12,6'd17,6'd40:packed_weights[3]=pattern_4;
6'd15:packed_weights[3]=(low_valid && ~pattern_1);
6'd18:packed_weights[3]=pattern_5;
6'd19:packed_weights[3]=pattern_0;
6'd26,6'd38:packed_weights[3]=pattern_6;
6'd28:packed_weights[3]=(low_valid && ~pattern_3);
6'd39:packed_weights[3]=(low_valid && ~pattern_6);
default:begin end endcase end
always @* begin packed_weights[4]=0;case(pair_address[7:2])
6'd0,6'd2,6'd24,6'd27,6'd34:packed_weights[4]=(low_valid && ~pattern_4);
6'd1,6'd14,6'd38:packed_weights[4]=(low_valid && ~pattern_6);
6'd3,6'd7,6'd8:packed_weights[4]=pattern_2;
6'd4,6'd32,6'd39:packed_weights[4]=(low_valid && ~pattern_2);
6'd5:packed_weights[4]=(low_valid && ~pattern_1);
6'd6,6'd10,6'd15,6'd19:packed_weights[4]=pattern_3;
6'd9,6'd20:packed_weights[4]=(low_valid && ~pattern_5);
6'd11,6'd21:packed_weights[4]=pattern_4;
6'd12,6'd17,6'd26,6'd37,6'd41:packed_weights[4]=pattern_6;
6'd13,6'd31:packed_weights[4]=pattern_1;
6'd16,6'd29,6'd30:packed_weights[4]=pattern_0;
6'd18,6'd22,6'd23,6'd25:packed_weights[4]=pattern_5;
6'd28,6'd33:packed_weights[4]=(low_valid && ~pattern_0);
6'd36,6'd40:packed_weights[4]=(low_valid && ~pattern_3);
default:begin end endcase end
always @* begin packed_weights[5]=0;case(pair_address[7:2])
6'd0,6'd10,6'd11,6'd39:packed_weights[5]=(low_valid && ~pattern_3);
6'd2,6'd20:packed_weights[5]=pattern_4;
6'd3,6'd8,6'd15,6'd17,6'd19,6'd21,6'd32,6'd36:packed_weights[5]=(low_valid && ~pattern_2);
6'd4,6'd35:packed_weights[5]=pattern_2;
6'd5,6'd34:packed_weights[5]=pattern_0;
6'd6,6'd9,6'd12,6'd14,6'd16,6'd24,6'd27,6'd40:packed_weights[5]=pattern_5;
6'd13,6'd29,6'd30:packed_weights[5]=(low_valid && ~pattern_0);
6'd18,6'd38:packed_weights[5]=(low_valid && ~pattern_4);
6'd22,6'd37,6'd41:packed_weights[5]=pattern_6;
6'd23:packed_weights[5]=(low_valid && ~pattern_1);
6'd25,6'd33:packed_weights[5]=pattern_3;
6'd26:packed_weights[5]=(low_valid && ~pattern_6);
default:begin end endcase end
endmodule
