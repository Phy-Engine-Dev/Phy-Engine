// Single-byte input with backpressure. Set ASCII, wait for can_accept, pulse
// char_commit, then release it. An event while busy is reported, not queued.
module tiny_byte_input (
    input clk, input rst_n,
    input [7:0] char_in, input char_commit,
    output reg [4:0] token, output reg valid, input ready,
    input accept_enable,
    output can_accept, output reg overflow, output reg invalid
);
    reg previous_commit;
    wire lower_letter = char_in >= 8'd97 && char_in <= 8'd122;
    wire upper_letter = char_in >= 8'd65 && char_in <= 8'd90;
    wire supported = lower_letter || upper_letter || char_in == 8'd32 ||
        char_in == 8'd10 || char_in == 8'd13;
    wire [4:0] decoded = lower_letter ? char_in - 8'd97 :
        upper_letter ? char_in - 8'd65 : char_in == 8'd32 ? 5'd26 : 5'd27;
    wire event_commit = char_commit && !previous_commit;
    assign can_accept = accept_enable && !valid;
    always @(posedge clk) begin
        if (!rst_n) begin
            previous_commit <= 0; token <= 0; valid <= 0;
            overflow <= 0; invalid <= 0;
        end else begin
            previous_commit <= char_commit;
            if (valid && ready) valid <= 0;
            if (event_commit) begin
                if (!supported) invalid <= 1;
                else if (!can_accept) overflow <= 1;
                else begin token <= decoded; valid <= 1; end
            end
        end
    end
endmodule
