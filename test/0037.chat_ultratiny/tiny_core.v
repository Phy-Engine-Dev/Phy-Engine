`include "model/weights.v"
// Dense integer neural inference. Only learned coefficients are constants.
module tiny_core(
    input wire clk, rst_n, clear,
    input wire input_valid,
    input wire [4:0] input_token,
    output wire input_ready,
    input wire start_generate,
    output reg output_valid,
    output reg [4:0] output_token,
    input wire output_ready,
    output wire busy
);
    localparam integer HIDDEN=4, WEIGHT_BITS=3,
                       WEIGHT_FRACTION=2, ACC_BITS=13;
    localparam integer H_BITS=$clog2(HIDDEN);
    localparam integer INDEX_BITS=(H_BITS<3)?3:H_BITS;
    localparam integer WX_BASE=0, WH_BASE=30*HIDDEN,
        BH_BASE=WH_BASE+HIDDEN*HIDDEN, WO_BASE=BH_BASE+HIDDEN,
        BO_BASE=WO_BASE+30*HIDDEN, WP_BASE=BO_BASE+30,
        WC_BASE=WP_BASE+6*HIDDEN, ADDRESS_BITS=9;
    localparam [3:0] IDLE=0, WX=1, BH=2, MAC=3, ACT=4,
        COMMIT=5, OUT_MAC=6, WAIT_OUT=7, POSITION=8;
    localparam signed [ACC_BITS-1:0] ROUND_BIAS=1<<(WEIGHT_FRACTION-1);
    localparam signed [ACC_BITS-1:0] MIN_SCORE={1'b1,{(ACC_BITS-1){1'b0}}};
    reg [3:0] state;
    reg [4:0] token, logit_token, best_token;
    reg [H_BITS-1:0] neuron;
    reg [INDEX_BITS-1:0] index;
    reg [5:0] reply_count;
    reg autoregressive;
    reg signed [6:0] hidden[0:HIDDEN-1], hidden_next[0:HIDDEN-1];
    reg signed [ACC_BITS-1:0] accumulator, best_score;
    reg [ADDRESS_BITS-1:0] address;
    wire signed [WEIGHT_BITS-1:0] weight_even, weight_odd;
    reg signed [WEIGHT_BITS-1:0] weight, output_bias_weight;
    wire [H_BITS-1:0] even_index=index[H_BITS-1:0];
    wire [H_BITS-1:0] odd_index=even_index|1'b1;
    wire signed [6:0] even_hidden=(state==OUT_MAC)?hidden_next[even_index]:hidden[even_index];
    wire signed [6:0] odd_hidden=(state==OUT_MAC)?hidden_next[odd_index]:hidden[odd_index];
    wire signed [WEIGHT_BITS+6:0] product_even=weight_even*even_hidden;
    wire signed [WEIGHT_BITS+6:0] product_odd=weight_odd*odd_hidden;
    wire signed [ACC_BITS-1:0] biased_weight={{(ACC_BITS-WEIGHT_BITS-6){weight[WEIGHT_BITS-1]}},weight,6'b0};
    wire signed [ACC_BITS-1:0] output_bias={{(ACC_BITS-WEIGHT_BITS-6){output_bias_weight[WEIGHT_BITS-1]}},output_bias_weight,6'b0};
    wire signed [ACC_BITS-1:0] adder_a=(state==OUT_MAC && index==0)?output_bias:accumulator;
    wire signed [ACC_BITS-1:0] completed_accumulator=adder_a+product_even+product_odd;
    wire signed [ACC_BITS-1:0] rounded=(accumulator+ROUND_BIAS)>>>WEIGHT_FRACTION;
    wire better=(logit_token==0)||(completed_accumulator>best_score);
    tiny_weights_pair weights(.pair_address(address[ADDRESS_BITS-1:1]),
        .weight_even(weight_even),.weight_odd(weight_odd));
    assign input_ready=(state==IDLE);
    assign busy=(state!=IDLE);
    always @* begin
        weight=0;
        case(address[0])
            1'b0:weight=weight_even;
            1'b1:weight=weight_odd;
            default:begin end
        endcase
    end
    always @* begin
        output_bias_weight=0;
        case(logit_token)
            5'd0:output_bias_weight=3'sd3;
            5'd1:output_bias_weight=3'sd0;
            5'd2:output_bias_weight=-3'sd2;
            5'd3:output_bias_weight=-3'sd2;
            5'd4:output_bias_weight=3'sd1;
            5'd5:output_bias_weight=-3'sd2;
            5'd6:output_bias_weight=-3'sd1;
            5'd7:output_bias_weight=3'sd0;
            5'd8:output_bias_weight=3'sd1;
            5'd9:output_bias_weight=-3'sd4;
            5'd10:output_bias_weight=-3'sd4;
            5'd11:output_bias_weight=3'sd3;
            5'd12:output_bias_weight=-3'sd1;
            5'd13:output_bias_weight=3'sd1;
            5'd14:output_bias_weight=3'sd3;
            5'd15:output_bias_weight=-3'sd4;
            5'd16:output_bias_weight=-3'sd4;
            5'd17:output_bias_weight=-3'sd1;
            5'd18:output_bias_weight=3'sd2;
            5'd19:output_bias_weight=3'sd2;
            5'd20:output_bias_weight=-3'sd1;
            5'd21:output_bias_weight=-3'sd4;
            5'd22:output_bias_weight=-3'sd1;
            5'd23:output_bias_weight=-3'sd4;
            5'd24:output_bias_weight=-3'sd1;
            5'd25:output_bias_weight=-3'sd4;
            5'd26:output_bias_weight=3'sd3;
            5'd28:output_bias_weight=3'sd3;
            default:begin end
        endcase
    end
    always @* begin
        address=0;
        case(state)
            WX:address=WX_BASE+token*HIDDEN+neuron;
            BH:address=BH_BASE+neuron;
            MAC:address=(autoregressive?WC_BASE:WH_BASE)+neuron*HIDDEN+index;
            POSITION:address=WP_BASE+neuron*6+index;
            OUT_MAC:address=WO_BASE+logit_token*HIDDEN+index;
            default:begin end
        endcase
    end
    integer j;
    always @(posedge clk or negedge rst_n) begin
        if(!rst_n) begin
            state<=WX;token<=29;neuron<=0;index<=0;logit_token<=0;
            accumulator<=0;best_score<=MIN_SCORE;best_token<=0;
            autoregressive<=0;reply_count<=0;output_valid<=0;output_token<=0;
            for(j=0;j<HIDDEN;j=j+1)hidden[j]<=0;
        end else if(clear) begin
            state<=WX;token<=29;neuron<=0;index<=0;logit_token<=0;
            accumulator<=0;best_score<=MIN_SCORE;best_token<=0;
            autoregressive<=0;reply_count<=0;output_valid<=0;output_token<=0;
            for(j=0;j<HIDDEN;j=j+1)hidden[j]<=0;
        end else begin
            case(state)
                IDLE:begin
                    if(input_valid)begin
                        token<=input_token;neuron<=0;autoregressive<=0;state<=WX;
                    end else if(start_generate)begin
                        token<=27;neuron<=0;autoregressive<=1;reply_count<=0;
                        logit_token<=0;best_token<=0;best_score<=MIN_SCORE;state<=WX;
                    end
                end
                WX:begin accumulator<=biased_weight;state<=BH;end
                BH:begin
                    accumulator<=accumulator+biased_weight;index<=0;
                    state<=autoregressive?POSITION:MAC;
                end
                POSITION:begin
                    if(reply_count[index])accumulator<=accumulator+biased_weight;
                    if(index==5)begin index<=0;state<=MAC;end
                    else index<=index+1'b1;
                end
                MAC:begin
                    accumulator<=completed_accumulator;
                    if(index==HIDDEN-2)state<=ACT;
                    else index<=index+2;
                end
                ACT:begin
                    if(rounded>63)hidden_next[neuron]<=7'sd63;
                    else if(rounded< -64)hidden_next[neuron]<=-7'sd64;
                    else hidden_next[neuron]<=rounded[6:0];
                    if(neuron==HIDDEN-1)state<=COMMIT;
                    else begin neuron<=neuron+1'b1;state<=WX;end
                end
                COMMIT:begin
                    if(!autoregressive)
                        for(j=0;j<HIDDEN;j=j+1)hidden[j]<=hidden_next[j];
                    if(autoregressive)begin
                        logit_token<=0;best_token<=0;best_score<=MIN_SCORE;
                        index<=0;state<=OUT_MAC;
                    end else state<=IDLE;
                end
                OUT_MAC:begin
                    accumulator<=completed_accumulator;
                    if(index==HIDDEN-2)begin
                        if(better)begin best_score<=completed_accumulator;best_token<=logit_token;end
                        if(logit_token==28)begin
                            output_token<=(reply_count>=63)?5'd28:(better?logit_token:best_token);
                            output_valid<=1;state<=WAIT_OUT;
                        end else begin
                            logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;
                            index<=0;
                        end
                    end else index<=index+2;
                end
                WAIT_OUT:begin
                    if(output_ready)begin
                        output_valid<=0;
                        if(output_token==28)begin autoregressive<=0;state<=IDLE;end
                        else begin token<=output_token;neuron<=0;reply_count<=reply_count+1'b1;state<=WX;end
                    end
                end
                default:state<=IDLE;
            endcase
        end
    end
endmodule
