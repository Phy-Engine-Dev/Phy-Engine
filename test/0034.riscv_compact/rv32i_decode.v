module rv32i_decode(input [31:0] instruction, output reg valid,
  output reg [2:0] alu_op, output reg shift, output reg [1:0] shift_mode,
  output [31:0] imm_i,imm_s,imm_b,imm_u,imm_j);
  wire [6:0] opcode=instruction[6:0], funct7=instruction[31:25];
  wire [2:0] funct3=instruction[14:12];
  assign imm_i={{20{instruction[31]}},instruction[31:20]};
  assign imm_s={{20{instruction[31]}},instruction[31:25],instruction[11:7]};
  assign imm_b={{19{instruction[31]}},instruction[31],instruction[7],instruction[30:25],instruction[11:8],1'b0};
  assign imm_u={instruction[31:12],12'd0};
  assign imm_j={{11{instruction[31]}},instruction[31],instruction[19:12],instruction[20],instruction[30:21],1'b0};
  always @* begin
    valid=1'b1; alu_op=3'd0; shift=1'b0; shift_mode=2'd0;
    case(opcode)
      7'h33,7'h13: begin
        case(funct3)
          3'd0: alu_op=(opcode==7'h33 && instruction[30]) ? 3'd1 : 3'd0;
          3'd1: begin shift=1'b1; shift_mode=2'd0; end
          3'd2: alu_op=3'd5;
          3'd3: alu_op=3'd6;
          3'd4: alu_op=3'd2;
          3'd5: begin shift=1'b1; shift_mode=instruction[30] ? 2'd2 : 2'd1; end
          3'd6: alu_op=3'd3;
          3'd7: alu_op=3'd4;
        endcase
        if(opcode==7'h33) begin
          if(funct7!=7'd0 && !(funct7==7'h20 && (funct3==3'd0 || funct3==3'd5))) valid=1'b0;
        end else if(shift) begin
          if(funct7!=7'd0 && !(funct7==7'h20 && funct3==3'd5)) valid=1'b0;
        end
      end
      7'h37: alu_op=3'd7;
      7'h17,7'h6f: begin end
      7'h67: if(funct3!=3'd0) valid=1'b0;
      7'h63: begin alu_op=3'd1; if(funct3==3'd2 || funct3==3'd3) valid=1'b0; end
      7'h03: if(!(funct3==0 || funct3==1 || funct3==2 || funct3==4 || funct3==5)) valid=1'b0;
      7'h23: if(funct3>3'd2) valid=1'b0;
      7'h0f: if(funct3>3'd1) valid=1'b0;
      7'h73: if(instruction!=32'h00000073 && instruction!=32'h00100073) valid=1'b0;
      default: valid=1'b0;
    endcase
  end
endmodule
