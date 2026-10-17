`include "chat_keyboard.v"
`include "model/weights.v"
`include "chat_lm.v"
`include "chat_font.v"
`include "chat_terminal.v"

// All inference, history storage and raster painting are synthesizable RTL.
// No host-side inference or reply lookup is used by the exported circuit.
module chat_top (
    input clk, input rst_n,
    input k_q,k_w,k_e,k_r,k_t,k_y,k_u,k_i,k_o,k_p,
    input k_a,k_s,k_d,k_f,k_g,k_h,k_j,k_k,k_l,k_enter,
    input k_z,k_x,k_c,k_v,k_b,k_n,k_m,k_space,
    input scroll_up, input scroll_down,
    output [4095:0] pixel,
    output ready, output busy, output input_overflow,
    output reg tx_valid, output reg [7:0] tx_char,
    output reg tx_reply
);
    wire [27:0] keys={k_space,k_m,k_n,k_b,k_v,k_c,k_x,k_z,
        k_enter,k_l,k_k,k_j,k_h,k_g,k_f,k_d,k_s,k_a,
        k_p,k_o,k_i,k_u,k_y,k_t,k_r,k_e,k_w,k_q};
    wire [4:0] key_token;
    wire key_valid, key_room;
    reg key_ready;
    chat_keyboard keyboard(.clk(clk),.rst_n(rst_n),.keys(keys),
        .token(key_token),.valid(key_valid),.ready(key_ready),
        .can_accept(key_room),.overflow(input_overflow));

    reg lm_clear,lm_in_valid,lm_generate,lm_out_ready;
    reg [4:0] lm_in_token;
    wire lm_in_ready,lm_out_valid,lm_busy;
    wire [4:0] lm_out_token;
    chat_lm language_model(.clk(clk),.rst_n(rst_n),.clear(lm_clear),
        .input_valid(lm_in_valid),.input_token(lm_in_token),
        .input_ready(lm_in_ready),.start_generate(lm_generate),
        .output_valid(lm_out_valid),.output_token(lm_out_token),
        .output_ready(lm_out_ready),.busy(lm_busy));

    reg terminal_valid;
    reg [7:0] terminal_char;
    wire terminal_ready,terminal_busy;
    chat_terminal terminal(.clk(clk),.reset_n(rst_n),
        .in_valid(terminal_valid),.in_ready(terminal_ready),.in_char(terminal_char),
        .scroll_up(scroll_up),.scroll_down(scroll_down),
        .display(pixel),.busy(terminal_busy));

    localparam CLEAR=0,WAIT_CLEAR=1,USER_U=2,USER_SPACE=3,
        INPUT_TEXT=4,WAIT_ENTER=5,ASSIST_A=6,ASSIST_SPACE=7,
        GENERATE=8,REPLY=9,NEWLINE=10;
    reg [3:0] state;
    wire terminal_take=terminal_valid && terminal_ready;
    wire key_take=key_valid && key_ready;
    wire lm_take=lm_out_valid && lm_out_ready;
    assign ready=key_room;
    assign busy=(state != INPUT_TEXT) || lm_busy || terminal_busy;

    function [7:0] token_ascii;
        input [4:0] value;
        begin
            if(value < 26) token_ascii={3'b000,value}+8'd97;
            else if(value == 26) token_ascii=8'd32;
            else token_ascii=8'd10;
        end
    endfunction

    always @* begin
        lm_clear=0; lm_in_valid=0; lm_in_token=key_token;
        lm_generate=0; lm_out_ready=0; key_ready=0;
        terminal_valid=0; terminal_char=0;
        case(state)
            CLEAR:lm_clear=1;
            USER_U:begin terminal_valid=1; terminal_char=8'd117; end
            USER_SPACE:begin terminal_valid=1; terminal_char=8'd32; end
            INPUT_TEXT:begin
                if(key_valid) begin
                    terminal_valid=lm_in_ready;
                    terminal_char=token_ascii(key_token);
                    lm_in_valid=terminal_ready;
                    key_ready=terminal_ready && lm_in_ready;
                end
            end
            ASSIST_A:begin terminal_valid=1; terminal_char=8'd97; end
            ASSIST_SPACE:begin terminal_valid=1; terminal_char=8'd32; end
            GENERATE:lm_generate=1;
            REPLY:begin
                if(lm_out_valid) begin
                    if(lm_out_token == 28 || lm_out_token >= 29)
                        lm_out_ready=1;
                    else begin
                        terminal_valid=1;
                        terminal_char=token_ascii(lm_out_token);
                        lm_out_ready=terminal_ready;
                    end
                end
            end
            NEWLINE:begin terminal_valid=1; terminal_char=8'd10; end
            default:begin end
        endcase
    end

    always @(posedge clk) begin
        if(!rst_n) begin
            state<=CLEAR; tx_valid<=0; tx_char<=0; tx_reply<=0;
        end else begin
            tx_valid<=terminal_take;
            if(terminal_take) begin
                tx_char<=terminal_char;
                tx_reply<=state == REPLY;
            end
            case(state)
                CLEAR:state<=WAIT_CLEAR;
                WAIT_CLEAR:if(lm_in_ready && !lm_busy) state<=USER_U;
                USER_U:if(terminal_take) state<=USER_SPACE;
                USER_SPACE:if(terminal_take) state<=INPUT_TEXT;
                INPUT_TEXT:if(key_take && key_token == 27) state<=WAIT_ENTER;
                WAIT_ENTER:if(lm_in_ready && !lm_busy) state<=ASSIST_A;
                ASSIST_A:if(terminal_take) state<=ASSIST_SPACE;
                ASSIST_SPACE:if(terminal_take) state<=GENERATE;
                GENERATE:state<=REPLY;
                REPLY:if(lm_take && lm_out_token == 28) state<=NEWLINE;
                NEWLINE:if(terminal_take) state<=CLEAR;
                default:state<=CLEAR;
            endcase
        end
    end
endmodule
