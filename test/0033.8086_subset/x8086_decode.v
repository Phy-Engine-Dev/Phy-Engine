// Actual 8086 byte encodings. Only 16-bit register operands are accepted.
module x8086_decode(input [7:0] opcode, input [7:0] modrm,
  output reg valid, output reg modrm_required, output reg [1:0] immediate_bytes,
  output reg [2:0] kind, output reg [2:0] alu_op, output reg compare_only,
  output reg group_valid, output reg [2:0] group_op, output reg group_compare);
  // kind: MOV=0, ALU=1, INC=2, DEC=3, JCC=4, JMP=5, HLT=6, NOP=7.
  // alu_op: ADD=0, SUB=1, AND=2, OR=3, XOR=4, MOV=5.
  always @* begin
    valid=1'b1; modrm_required=1'b0; immediate_bytes=2'd0;
    kind=3'd1; alu_op=3'd0; compare_only=1'b0;
    case (opcode)
      8'hb8,8'hb9,8'hba,8'hbb,8'hbc,8'hbd,8'hbe,8'hbf:
        begin kind=3'd0; alu_op=3'd5; immediate_bytes=2'd2; end
      8'h89,8'h8b: begin kind=3'd0; alu_op=3'd5; modrm_required=1'b1; end
      8'h01,8'h03: begin alu_op=3'd0; modrm_required=1'b1; end
      8'h29,8'h2b: begin alu_op=3'd1; modrm_required=1'b1; end
      8'h39,8'h3b: begin alu_op=3'd1; compare_only=1'b1; modrm_required=1'b1; end
      8'h21,8'h23: begin alu_op=3'd2; modrm_required=1'b1; end
      8'h09,8'h0b: begin alu_op=3'd3; modrm_required=1'b1; end
      8'h31,8'h33: begin alu_op=3'd4; modrm_required=1'b1; end
      8'h05: begin alu_op=3'd0; immediate_bytes=2'd2; end
      8'h2d: begin alu_op=3'd1; immediate_bytes=2'd2; end
      8'h3d: begin alu_op=3'd1; compare_only=1'b1; immediate_bytes=2'd2; end
      8'h25: begin alu_op=3'd2; immediate_bytes=2'd2; end
      8'h0d: begin alu_op=3'd3; immediate_bytes=2'd2; end
      8'h35: begin alu_op=3'd4; immediate_bytes=2'd2; end
      8'h81: begin modrm_required=1'b1; immediate_bytes=2'd2; end
      8'h83: begin modrm_required=1'b1; immediate_bytes=2'd1; end
      8'h40,8'h41,8'h42,8'h43,8'h44,8'h45,8'h46,8'h47: begin kind=3'd2; alu_op=3'd0; end
      8'h48,8'h49,8'h4a,8'h4b,8'h4c,8'h4d,8'h4e,8'h4f: begin kind=3'd3; alu_op=3'd1; end
      8'h74,8'h75: begin kind=3'd4; immediate_bytes=2'd1; end
      8'heb: begin kind=3'd5; immediate_bytes=2'd1; end
      8'he9: begin kind=3'd5; immediate_bytes=2'd2; end
      8'hf4: kind=3'd6;
      8'h90: kind=3'd7;
      default: valid=1'b0;
    endcase
    group_valid=1'b1; group_op=3'd0; group_compare=1'b0;
    case (modrm[5:3])
      3'd0: group_op=3'd0;
      3'd1: group_op=3'd3;
      3'd4: group_op=3'd2;
      3'd5: group_op=3'd1;
      3'd6: group_op=3'd4;
      3'd7: begin group_op=3'd1; group_compare=1'b1; end
      default: group_valid=1'b0; // ADC/SBB are outside this subset.
    endcase
  end
endmodule
