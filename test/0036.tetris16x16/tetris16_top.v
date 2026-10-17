`include "tetris16_collision.v"
`include "tetris16_display.v"
`include "tetris16_rng.v"
`include "tetris16_core.v"

// Self-contained digital top for HDL simulation and ordinary synthesis.
module tetris16_top #(
    parameter integer GRAVITY_CYCLES = 32,
    parameter integer SOFT_DROP_CYCLES = 4
) (
    input clk,
    input rst_n,
    input [6:0] in,
    output [255:0] pix,
    output game_over,
    output paused,
    output [7:0] lines
);
    // The saved circuit starts without requiring a player-operated reset.
    // Only init0 is used: strict physical synthesis supports that boot state.
    // The first rising edge holds reset; its following falling edge releases
    // reset. The guard also rejects an initial inverted-clock pseudo edge.
    reg seen_first_clock = 1'b0;
    reg boot_ready = 1'b0;
    always @(posedge clk) begin
        seen_first_clock <= 1'b1;
    end
    always @(negedge clk) begin
        boot_ready <= seen_first_clock;
    end
    wire core_rst_n = rst_n & boot_ready;
    wire [3:0] random_bits;
    tetris16_rng rng (.clk(clk), .rst_n(core_rst_n), .random_bits(random_bits));
    tetris16_core #(.GRAVITY_CYCLES(GRAVITY_CYCLES), .SOFT_DROP_CYCLES(SOFT_DROP_CYCLES))
        core (.clk(clk), .rst_n(core_rst_n), .in(in), .random_bits(random_bits),
              .pix(pix), .game_over(game_over), .paused(paused), .lines(lines));
endmodule

// Physical-export top: four inputs are replaced with PhysicsLab's actual
// Random Generator4 element by the SAV fixture, preserving this core logic.
module tetris16_external_rng_top #(
    parameter integer GRAVITY_CYCLES = 32,
    parameter integer SOFT_DROP_CYCLES = 4
) (
    input clk,
    input rst_n,
    input [6:0] in,
    input [3:0] random_bits,
    output [255:0] pix,
    output game_over,
    output paused,
    output [7:0] lines
);
    reg seen_first_clock = 1'b0;
    reg boot_ready = 1'b0;
    always @(posedge clk) begin
        seen_first_clock <= 1'b1;
    end
    always @(negedge clk) begin
        boot_ready <= seen_first_clock;
    end
    wire core_rst_n = rst_n & boot_ready;
    tetris16_core #(.GRAVITY_CYCLES(GRAVITY_CYCLES), .SOFT_DROP_CYCLES(SOFT_DROP_CYCLES))
        core (.clk(clk), .rst_n(core_rst_n), .in(in), .random_bits(random_bits),
              .pix(pix), .game_over(game_over), .paused(paused), .lines(lines));
endmodule
