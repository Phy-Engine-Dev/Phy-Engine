// Decimal ASCII byte input plus a commit switch. Hold the byte stable before
// commit rises; release commit before submitting the next character.
module chat_byte_input #(
    parameter integer DEPTH=4
) (
    input clk,input rst_n,
    input [7:0] char_in,input char_commit,
    output [4:0] token,output valid,input ready,
    output can_accept,output reg overflow,output reg invalid
);
    reg previous_commit;
    localparam POINTER_BITS=$clog2(DEPTH);
    reg [4:0] queue [0:DEPTH-1];
    reg [POINTER_BITS-1:0] read_ptr,write_ptr;
    reg [POINTER_BITS:0] count;
    wire lower_letter=char_in>=8'd97 && char_in<=8'd122;
    wire upper_letter=char_in>=8'd65 && char_in<=8'd90;
    wire supported=lower_letter || upper_letter || char_in==8'd32 ||
        char_in==8'd10 || char_in==8'd13;
    wire [4:0] input_token=lower_letter ? char_in-8'd97 :
        upper_letter ? char_in-8'd65 : char_in==8'd32 ? 5'd26 : 5'd27;
    wire event_commit=char_commit && !previous_commit;
    wire pop=valid && ready;
    wire push=event_commit && supported && (count<DEPTH || pop);
    assign valid=count!=0;
    assign token=valid ? queue[read_ptr] : 5'd0;
    assign can_accept=count<DEPTH;
    always @(posedge clk) begin
        if(!rst_n) begin
            previous_commit<=0; read_ptr<=0; write_ptr<=0;
            count<=0; overflow<=0; invalid<=0;
        end else begin
            previous_commit<=char_commit;
            if(event_commit && !supported) invalid<=1;
            if(event_commit && supported && !push) overflow<=1;
            if(push) begin queue[write_ptr]<=input_token; write_ptr<=write_ptr+1'b1; end
            if(pop) read_ptr<=read_ptr+1'b1;
            case({push,pop})
                2'b10:count<=count+1'b1;
                2'b01:count<=count-1'b1;
                default:count<=count;
            endcase
        end
    end
endmodule
