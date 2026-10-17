// Small learned character language model. No response lookup or host inference.
// Hidden Q6 recurrence and greedy decoding match train_model.integer_reply.
// All neurons and vocabulary logits share one multiply/accumulate datapath.
module chat_lm #(
    parameter integer HIDDEN = 16,
    parameter integer WEIGHT_FRACTION = 4,
    parameter integer WEIGHT_BITS = 5,
    parameter integer CONDITIONAL = 1,
    parameter integer INDEPENDENT_CONTEXT = 1,
    parameter integer ACC_BITS = (WEIGHT_BITS == 8) ? 21 : WEIGHT_BITS + $clog2(HIDDEN+8) + 6,
    parameter integer MAX_REPLY = 64
) (
    input wire clk,
    input wire rst_n,
    input wire clear,
    input wire input_valid,
    input wire [4:0] input_token,
    output wire input_ready,
    input wire start_generate,
    output reg output_valid,
    output reg [4:0] output_token,
    input wire output_ready,
    output wire busy
);
    localparam integer WX_BASE = 0;
    localparam integer WH_BASE = 30 * HIDDEN;
    localparam integer BH_BASE = WH_BASE + HIDDEN * HIDDEN;
    localparam integer WO_BASE = BH_BASE + HIDDEN;
    localparam integer BO_BASE = WO_BASE + 30 * HIDDEN;
    localparam integer WP_BASE = BO_BASE + 30;
    localparam integer WC_BASE = WP_BASE + 6*HIDDEN;
    localparam integer ADDRESS_BITS = $clog2(WP_BASE + (CONDITIONAL ? 6*HIDDEN : 0) + (INDEPENDENT_CONTEXT ? HIDDEN*HIDDEN : 0));
    localparam integer INDEX_BITS = $clog2(HIDDEN);
    localparam [3:0] IDLE=0, WX=1, BH=2, MAC=3, ACT=4, COMMIT=5,
                     OUT_BIAS=6, OUT_MAC=7, OUT_CHECK=8, WAIT_OUT=9, POSITION=10;

    reg [3:0] state;
    reg [4:0] token;
    reg [4:0] logit_token;
    reg [INDEX_BITS-1:0] neuron;
    reg [INDEX_BITS-1:0] index;
    reg signed [6:0] hidden [0:HIDDEN-1];
    reg signed [6:0] hidden_next [0:HIDDEN-1];
    reg signed [ACC_BITS-1:0] accumulator;
    reg signed [ACC_BITS-1:0] best_score;
    reg [4:0] best_token;
    reg autoregressive;
    reg [6:0] reply_count;
    reg [ADDRESS_BITS-1:0] address;
    wire signed [WEIGHT_BITS-1:0] weight;
    wire signed [6:0] mac_hidden = (CONDITIONAL && state == OUT_MAC) ? hidden_next[index] : hidden[index];
    wire signed [WEIGHT_BITS+6:0] product = weight * mac_hidden;
    wire signed [ACC_BITS-1:0] biased_weight = {{(ACC_BITS-WEIGHT_BITS-6){weight[WEIGHT_BITS-1]}}, weight, 6'b0};
    localparam signed [ACC_BITS-1:0] ROUND_BIAS = 1 << (WEIGHT_FRACTION-1);
    localparam signed [ACC_BITS-1:0] MIN_SCORE = {1'b1,{(ACC_BITS-1){1'b0}}};
    wire signed [ACC_BITS-1:0] rounded = (accumulator + ROUND_BIAS) >>> WEIGHT_FRACTION;
    wire signed [ACC_BITS-1:0] completed_accumulator = accumulator + product;
    wire better = logit_token == 0 || completed_accumulator > best_score;
    integer j;

    chat_lm_weights weights(.address(address), .value(weight));
    assign input_ready = state == IDLE;
    assign busy = state != IDLE;

    // One ROM address port is reused for all recurrent and output weights.
    always @* begin
        address = 0;
        case (state)
            WX: address = WX_BASE + token * HIDDEN + neuron;
            BH: address = BH_BASE + neuron;
            MAC: address = ((INDEPENDENT_CONTEXT && autoregressive) ? WC_BASE : WH_BASE) + neuron * HIDDEN + index;
            OUT_BIAS: address = BO_BASE + logit_token;
            OUT_MAC: address = WO_BASE + logit_token * HIDDEN + index;
            POSITION: address = WP_BASE + neuron * 6 + index;
            default: address = 0;
        endcase
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= WX;
            token <= 5'd29; // BOS is consumed after reset/clear.
            logit_token <= 0;
            neuron <= 0;
            index <= 0;
            accumulator <= 0;
            best_score <= MIN_SCORE;
            best_token <= 0;
            autoregressive <= 0;
            reply_count <= 0;
            output_valid <= 0;
            output_token <= 0;
            for (j=0; j<HIDDEN; j=j+1) begin
                hidden[j] <= 0;
            end
        end else if (clear) begin
            state <= WX;
            token <= 5'd29;
            logit_token <= 0;
            neuron <= 0;
            index <= 0;
            accumulator <= 0;
            best_score <= MIN_SCORE;
            best_token <= 0;
            autoregressive <= 0;
            reply_count <= 0;
            output_valid <= 0;
            output_token <= 0;
            for (j=0; j<HIDDEN; j=j+1) begin
                hidden[j] <= 0;
            end
        end else begin
            case (state)
                IDLE: begin
                    if (input_valid) begin
                        token <= input_token;
                        neuron <= 0;
                        autoregressive <= 0;
                        state <= WX;
                    end else if (start_generate) begin
                        autoregressive <= 1;
                        reply_count <= 0;
                        logit_token <= 0;
                        best_score <= MIN_SCORE;
                        best_token <= 0;
                        if (CONDITIONAL) begin
                            token <= 5'd27;
                            neuron <= 0;
                            state <= WX;
                        end else state <= OUT_BIAS;
                    end
                end
                WX: begin
                    accumulator <= biased_weight;
                    state <= BH;
                end
                BH: begin
                    accumulator <= accumulator + biased_weight;
                    index <= 0;
                    state <= (CONDITIONAL && autoregressive) ? POSITION : MAC;
                end
                POSITION: begin
                    if (reply_count[index]) accumulator <= accumulator + biased_weight;
                    if (index == 5) begin
                        index <= 0;
                        state <= MAC;
                    end else index <= index + 1'b1;
                end
                MAC: begin
                    accumulator <= accumulator + product;
                    if (index == HIDDEN-1) state <= ACT;
                    else index <= index + 1'b1;
                end
                ACT: begin
                    if (rounded > 21'sd63) hidden_next[neuron] <= 7'sd63;
                    else if (rounded < -21'sd64) hidden_next[neuron] <= -7'sd64;
                    else hidden_next[neuron] <= rounded[6:0];
                    if (neuron == HIDDEN-1) state <= COMMIT;
                    else begin
                        neuron <= neuron + 1'b1;
                        state <= WX;
                    end
                end
                COMMIT: begin
                    // The conditional decoder reuses the live bank as frozen
                    // prompt context and the existing scratch bank as its output.
                    if (!CONDITIONAL || !autoregressive)
                        for (j=0; j<HIDDEN; j=j+1) hidden[j] <= hidden_next[j];
                    if (autoregressive) begin
                        logit_token <= 0;
                        best_score <= MIN_SCORE;
                        best_token <= 0;
                        state <= OUT_BIAS;
                    end else state <= IDLE;
                end
                OUT_BIAS: begin
                    accumulator <= biased_weight;
                    index <= 0;
                    state <= OUT_MAC;
                end
                OUT_MAC: begin
                    accumulator <= completed_accumulator;
                    if (index == HIDDEN-1) begin
                        if (better) begin
                            best_score <= completed_accumulator;
                            best_token <= logit_token;
                        end
                        if (logit_token == 28) begin
                            // Compare the sum including this final product.
                            // SEP/BOS remain context controls, never reply tokens.
                            output_token <= (reply_count >= MAX_REPLY-1) ? 5'd28 : (better ? logit_token : best_token);
                            output_valid <= 1;
                            state <= WAIT_OUT;
                        end else begin
                            logit_token <= (logit_token == 26) ? 5'd28 : logit_token + 1'b1;
                            state <= OUT_BIAS;
                        end
                    end else index <= index + 1'b1;
                end
                WAIT_OUT: begin
                    if (output_ready) begin
                        output_valid <= 0;
                        if (output_token == 28) begin
                            autoregressive <= 0;
                            state <= IDLE;
                        end else begin
                            token <= output_token;
                            neuron <= 0;
                            reply_count <= reply_count + 1'b1;
                            state <= WX;
                        end
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
