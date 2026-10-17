// PhysicsLab's Full Adder is one element, with sum and carry outputs.
// Keep this primitive through generic Boolean mapping instead of expanding it.
`ifdef PHY_ENGINE_FORMAL
module PE_FULL_ADDER(input A, input B, input CI, output Y, output CO);
  assign Y = A ^ B ^ CI;
  assign CO = (A & B) | (A & CI) | (B & CI);
endmodule
`else
(* blackbox *)
module PE_FULL_ADDER(input A, input B, input CI, output Y, output CO);
endmodule
`endif

// Resolve constant arithmetic before committing to a physical macro. Two
// known equal inputs make carry constant; unequal inputs forward the third.
(* techmap_celltype = "PE_FULL_ADDER" *)
module _11_physicslab_fa_constants(A, B, CI, Y, CO);
  parameter _TECHMAP_CONSTMSK_A_ = 0;
  parameter _TECHMAP_CONSTVAL_A_ = 0;
  parameter _TECHMAP_CONSTMSK_B_ = 0;
  parameter _TECHMAP_CONSTVAL_B_ = 0;
  parameter _TECHMAP_CONSTMSK_CI_ = 0;
  parameter _TECHMAP_CONSTVAL_CI_ = 0;
  input A, B, CI;
  output Y, CO;
  localparam KA = _TECHMAP_CONSTMSK_A_ && ((_TECHMAP_CONSTVAL_A_ === 1'b0) || (_TECHMAP_CONSTVAL_A_ === 1'b1));
  localparam KB = _TECHMAP_CONSTMSK_B_ && ((_TECHMAP_CONSTVAL_B_ === 1'b0) || (_TECHMAP_CONSTVAL_B_ === 1'b1));
  localparam KC = _TECHMAP_CONSTMSK_CI_ && ((_TECHMAP_CONSTVAL_CI_ === 1'b0) || (_TECHMAP_CONSTVAL_CI_ === 1'b1));
  wire _TECHMAP_FAIL_ = !((KA && KB) || (KA && KC) || (KB && KC));
  generate
    if(KA && KB) begin
      assign Y = (_TECHMAP_CONSTVAL_A_ ^ _TECHMAP_CONSTVAL_B_) ? ~CI : CI;
      assign CO = (_TECHMAP_CONSTVAL_A_ == _TECHMAP_CONSTVAL_B_) ? _TECHMAP_CONSTVAL_A_ : CI;
    end else if(KA && KC) begin
      assign Y = (_TECHMAP_CONSTVAL_A_ ^ _TECHMAP_CONSTVAL_CI_) ? ~B : B;
      assign CO = (_TECHMAP_CONSTVAL_A_ == _TECHMAP_CONSTVAL_CI_) ? _TECHMAP_CONSTVAL_A_ : B;
    end else if(KB && KC) begin
      assign Y = (_TECHMAP_CONSTVAL_B_ ^ _TECHMAP_CONSTVAL_CI_) ? ~A : A;
      assign CO = (_TECHMAP_CONSTVAL_B_ == _TECHMAP_CONSTVAL_CI_) ? _TECHMAP_CONSTVAL_B_ : A;
    end
  endgenerate
endmodule

(* techmap_celltype = "$alu" *)
module _10_physicslab_alu(A, B, CI, BI, X, Y, CO);
  parameter A_SIGNED = 0;
  parameter B_SIGNED = 0;
  parameter A_WIDTH = 1;
  parameter B_WIDTH = 1;
  parameter Y_WIDTH = 1;

  input [A_WIDTH-1:0] A;
  input [B_WIDTH-1:0] B;
  input CI, BI;
  output [Y_WIDTH-1:0] X, Y, CO;

  // $pos supplies precisely the input truncation/sign extension used by $alu.
  wire [Y_WIDTH-1:0] a_extended, b_extended;
  generate
    if(A_WIDTH == 0) begin
      assign a_extended = {Y_WIDTH{1'b0}};
    end else begin
      \$pos #(.A_SIGNED(A_SIGNED), .A_WIDTH(A_WIDTH), .Y_WIDTH(Y_WIDTH))
          extend_a(.A(A), .Y(a_extended));
    end
    if(B_WIDTH == 0) begin
      assign b_extended = {Y_WIDTH{1'b0}};
    end else begin
      \$pos #(.A_SIGNED(B_SIGNED), .A_WIDTH(B_WIDTH), .Y_WIDTH(Y_WIDTH))
          extend_b(.A(B), .Y(b_extended));
    end
  endgenerate

  wire [Y_WIDTH-1:0] b_effective = b_extended ^ {Y_WIDTH{BI}};
  wire [Y_WIDTH:0] carry;
  assign carry[0] = CI;
  assign X = a_extended ^ b_effective;
  assign CO = carry[Y_WIDTH:1];

  genvar bit_index;
  generate
    for(bit_index = 0; bit_index < Y_WIDTH; bit_index = bit_index + 1) begin: bit_slice
      PE_FULL_ADDER full_adder(
          .A(a_extended[bit_index]), .B(b_effective[bit_index]), .CI(carry[bit_index]),
          .Y(Y[bit_index]), .CO(carry[bit_index+1]));
    end
  endgenerate
endmodule

(* techmap_celltype = "$fa" *)
module _10_physicslab_fa(A, B, C, X, Y);
  parameter WIDTH = 1;
  input [WIDTH-1:0] A, B, C;
  // $fa names carry X and sum Y.
  output [WIDTH-1:0] X, Y;
  genvar bit_index;
  generate
    for(bit_index = 0; bit_index < WIDTH; bit_index = bit_index + 1) begin: bit_slice
      PE_FULL_ADDER full_adder(
          .A(A[bit_index]), .B(B[bit_index]), .CI(C[bit_index]),
          .Y(Y[bit_index]), .CO(X[bit_index]));
    end
  endgenerate
endmodule
