// Test one cell of a candidate placement. The core checks four cells serially,
// sharing one board lookup across movement, rotation, gravity and spawning.
module tetris16_collision (
    input [159:0] board,
    input [2:0] piece,
    input [1:0] rotation,
    input [1:0] cell_id,
    input signed [5:0] piece_x,
    input [4:0] piece_y,
    output collision
);
    `include "tetris16_shapes.vh"

    wire [15:0] cells = tetris16_cells(piece, rotation);
    wire [3:0] offset = cells[cell_id*4 +: 4];
    wire signed [5:0] cell_x = piece_x + $signed({4'b0000, offset[1:0]});
    wire [5:0] cell_y = {1'b0, piece_y} + {4'b0000, offset[3:2]};
    wire [7:0] row_base = {1'b0, cell_y[3:0], 3'b000} +
                         {3'b000, cell_y[3:0], 1'b0};
    wire [7:0] index = row_base + {2'b00, cell_x};
    wire outside = cell_x[5] || (cell_x >= 6'sd10) || (cell_y >= 6'd16);
    assign collision = outside || board[index];
endmodule
