// Independent reset contract: both values/polarities/edges and enable polarities.
module async_reset_fixture(input clk, input arst_n, input arst_p, input en,
  input [1:0] data,
  output reg [1:0] q_pn, q_pp, q_nn, q_np,
  output reg [1:0] e_pn, e_pp, e_nn, e_np,
  output reg [1:0] r_pn, c_pn, r_np, c_np, s_pn, s_np);
  always @(posedge clk or negedge arst_n) begin
    if(!arst_n) begin q_pn<=2'b01;e_pn<=2'b10;r_pn<=2'b10;c_pn<=2'b01;end
    else begin q_pn<=data;if(en)e_pn<=data;r_pn<=data;c_pn<=r_pn;end
  end
  always @(posedge clk or posedge arst_p) begin
    if(arst_p) begin q_pp<=2'b10;e_pp<=2'b01;end
    else begin q_pp<=data;if(!en)e_pp<=data;end
  end
  always @(negedge clk or negedge arst_n) begin
    if(!arst_n) begin q_nn<=2'b10;e_nn<=2'b01;end
    else begin q_nn<=data;if(en)e_nn<=data;end
  end
  always @(negedge clk or posedge arst_p) begin
    if(arst_p) begin q_np<=2'b01;e_np<=2'b10;r_np<=2'b11;c_np<=2'b00;end
    else begin q_np<=data;if(!en)e_np<=data;r_np<=data;c_np<=r_np;end
  end
  // These ordinary downstream FFs must sample old async Q when reset and
  // their active clock edge occur in the same Verilog event slot.
  always @(posedge clk) s_pn<=q_pn;
  always @(negedge clk) s_np<=q_np;
endmodule

// Equivalent source with reversed process creation order.
module async_reset_fixture_reverse(input clk, input arst_n, input arst_p, input en,
  input [1:0] data,
  output reg [1:0] q_pn, q_pp, q_nn, q_np,
  output reg [1:0] e_pn, e_pp, e_nn, e_np,
  output reg [1:0] r_pn, c_pn, r_np, c_np, s_pn, s_np);
  always @(negedge clk) s_np<=q_np;
  always @(posedge clk) s_pn<=q_pn;
  always @(negedge clk or posedge arst_p) begin
    if(arst_p) begin q_np<=2'b01;e_np<=2'b10;r_np<=2'b11;c_np<=2'b00;end
    else begin q_np<=data;if(!en)e_np<=data;r_np<=data;c_np<=r_np;end
  end
  always @(negedge clk or negedge arst_n) begin
    if(!arst_n) begin q_nn<=2'b10;e_nn<=2'b01;end
    else begin q_nn<=data;if(en)e_nn<=data;end
  end
  always @(posedge clk or posedge arst_p) begin
    if(arst_p) begin q_pp<=2'b10;e_pp<=2'b01;end
    else begin q_pp<=data;if(!en)e_pp<=data;end
  end
  always @(posedge clk or negedge arst_n) begin
    if(!arst_n) begin q_pn<=2'b01;e_pn<=2'b10;r_pn<=2'b10;c_pn<=2'b01;end
    else begin q_pn<=data;if(en)e_pn<=data;r_pn<=data;c_pn<=r_pn;end
  end
endmodule
