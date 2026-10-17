// One rising key transition produces one token. A held key does not repeat.
// FIFO depth bounds bursts while inference and display painting are stalled.
module chat_keyboard (
    input clk, input rst_n,
    input [27:0] keys,
    output [4:0] token,
    output valid,
    input ready,
    output can_accept,
    output reg overflow
);
    reg [27:0] previous;
    reg [4:0] queue [0:15];
    reg [3:0] read_ptr, write_ptr;
    reg [4:0] count;
    wire [27:0] pressed = keys & ~previous;
    wire pop = valid && ready;
    wire push = (|pressed) && (count < 16 || pop);
    reg [4:0] pressed_token;
    integer i;

    function [4:0] key_token;
        input integer index;
        begin
            case (index)
                0:key_token=16; 1:key_token=22; 2:key_token=4;
                3:key_token=17; 4:key_token=19; 5:key_token=24;
                6:key_token=20; 7:key_token=8; 8:key_token=14;
                9:key_token=15; 10:key_token=0; 11:key_token=18;
                12:key_token=3; 13:key_token=5; 14:key_token=6;
                15:key_token=7; 16:key_token=9; 17:key_token=10;
                18:key_token=11; 19:key_token=27; 20:key_token=25;
                21:key_token=23; 22:key_token=2; 23:key_token=21;
                24:key_token=1; 25:key_token=13; 26:key_token=12;
                default:key_token=26;
            endcase
        end
    endfunction

    always @* begin
        pressed_token=0;
        // Lowest keyboard position wins if keys rise simultaneously.
        for(i=27;i>=0;i=i-1)
            if(pressed[i]) pressed_token=key_token(i);
    end
    assign valid = count != 0;
    assign token = valid ? queue[read_ptr] : 5'd0;
    assign can_accept = count < 16;

    always @(posedge clk) begin
        if(!rst_n) begin
            previous<=0; read_ptr<=0; write_ptr<=0; count<=0; overflow<=0;
        end else begin
            previous<=keys;
            if((|pressed) && !push) overflow<=1;
            if(push) begin
                queue[write_ptr]<=pressed_token;
                write_ptr<=write_ptr+1'b1;
            end
            if(pop) read_ptr<=read_ptr+1'b1;
            case({push,pop})
                2'b10:count<=count+1'b1;
                2'b01:count<=count-1'b1;
                default:count<=count;
            endcase
        end
    end
endmodule
