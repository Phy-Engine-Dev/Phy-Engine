// One-bit ALU reused for 32 clocks. Inputs remain stable until done/consume.
// The result and comparison flags remain stable while the register-ring commit waits.
module rv32i_alu(input clk,input rst_n,input start,input consume,input [2:0] op,
  input [31:0] a,b,output reg [31:0] result,output reg equal,signed_less,unsigned_less,
  output reg busy,output reg done);
  reg [4:0] bit_index;
  reg [2:0] operation;
  reg carry,equal_so_far;
  wire subtract=operation==3'd1 || operation==3'd5 || operation==3'd6;
  wire av=a[bit_index],bv=b[bit_index];
  wire [1:0] add_bit={1'b0,av}+{1'b0,(bv^subtract)}+carry;
  wire signed_final=(av^bv) ? av : add_bit[0];
  reg result_bit;
  always @* begin
    case(operation)
      3'd2:result_bit=av^bv;
      3'd3:result_bit=av|bv;
      3'd4:result_bit=av&bv;
      3'd7:result_bit=bv;
      default:result_bit=add_bit[0];
    endcase
  end
  always @(posedge clk) begin
    if(!rst_n) begin busy<=0;done<=0;bit_index<=0;operation<=0;carry<=0;equal_so_far<=1;equal<=0;signed_less<=0;unsigned_less<=0;end
    else begin
      if(consume) done<=0;
      if(start && !busy && !done) begin
        operation<=op;bit_index<=0;busy<=1;equal_so_far<=1;
        carry<=op==3'd1 || op==3'd5 || op==3'd6;
      end else if(busy) begin
        result<={result_bit,result[31:1]};carry<=add_bit[1];
        equal_so_far<=equal_so_far && !(av^bv);bit_index<=bit_index+5'd1;
        if(bit_index==31) begin
          busy<=0;done<=1;equal<=equal_so_far && !(av^bv);
          signed_less<=signed_final;unsigned_less<=!add_bit[1];
          if(operation==3'd5) result<={31'd0,signed_final};
          if(operation==3'd6) result<={31'd0,!add_bit[1]};
        end
      end
    end
  end
endmodule
