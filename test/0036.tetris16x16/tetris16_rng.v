// Maximal-period 16-bit Fibonacci LFSR; the all-zero lock state is avoided.
// The core rejection-samples the resulting nibble to obtain seven piece IDs.
module tetris16_rng (
    input clk,
    input rst_n,
    output [3:0] random_bits
);
    reg [15:0] lfsr;
    wire feedback = lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10];
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) lfsr <= 16'h1ace;
        else lfsr <= {lfsr[14:0], feedback};
    end
    assign random_bits = lfsr[3:0];
endmodule
