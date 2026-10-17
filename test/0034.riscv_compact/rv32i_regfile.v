// Rotating 31-word architectural register file. No variable-width read mux or
// per-word data-enable bank: a fixed ring rotates every clock. Software must
// initialize x1..x31; x0 is zero. Read/write requests wait for their word at front.
module rv32i_regfile(input clk,input rst_n,input we,input [4:0] waddr,input [31:0] wdata,
  input [4:0] raddr,output [31:0] rdata,output read_valid,output write_ready,
  input [4:0] debug_reg,input [1:0] debug_byte,output [7:0] debug_data,output debug_valid);
  reg [31:0] ring [0:30];
  reg [4:0] front_index;
  integer i;
  reg [7:0] debug_capture;
  reg [6:0] debug_key;
  reg debug_seen;
  wire [7:0] front_byte=ring[0][debug_byte*8 +: 8];
  assign debug_data=debug_reg==0 ? 8'd0 : debug_capture;
  assign debug_valid=debug_reg==0 || debug_seen && debug_key=={debug_reg,debug_byte};
  assign rdata=raddr==0 ? 32'd0 : ring[0];
  assign read_valid=raddr==0 || raddr==front_index;
  assign write_ready=waddr==0 || waddr==front_index;
  always @(posedge clk) begin
    for(i=0;i<30;i=i+1) ring[i]<=ring[i+1];
    ring[30]<=we && waddr!=0 && write_ready ? wdata : ring[0];
    if(!rst_n) front_index<=5'd1;
    else front_index<=front_index==31 ? 5'd1 : front_index+5'd1;
    // Snapshot one requested byte whenever its architectural word reaches the front.
    // Software queries after halt, while clocks continue rotating the unchanged ring.
    if(!rst_n) begin debug_capture<=0;debug_key<=0;debug_seen<=0;end
    else if(debug_reg==front_index) begin
      debug_capture<=front_byte;debug_key<={debug_reg,debug_byte};debug_seen<=1;
    end
    else if(debug_key!={debug_reg,debug_byte}) debug_seen<=0;
    // A same-edge write changes the architectural word after this read snapshot.
    if(rst_n && we && write_ready && waddr==debug_reg && waddr!=0) debug_seen<=0;
  end
endmodule
