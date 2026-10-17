// Entire 16x16 display: 10x16 field, divider, 4x4 next preview and status.
module tetris16_display (
    input [159:0] board,
    input [2:0] piece,
    input [1:0] rotation,
    input signed [5:0] piece_x,
    input [4:0] piece_y,
    input [2:0] next_piece,
    input active_visible,
    input game_over,
    input paused,
    input [7:0] lines,
    output [255:0] pix
);
    `include "tetris16_shapes.vh"

    // Every standard tetromino is the union of at most two rectangles.
    // Each rectangle is {height_minus_1,width_minus_1,y,x}, two bits each.
    // The second rectangle is disabled for I and O. This factors pixel
    // membership into two shared column ranges and two shared row ranges.
    function [15:0] rectangles;
        input [2:0] shape;
        input [1:0] turn;
        begin
            case (shape)
                3'd0: case (turn)
                    2'd0: rectangles = 16'h0034;
                    2'd1: rectangles = 16'h00c2;
                    2'd2: rectangles = 16'h0038;
                    default: rectangles = 16'h00c1;
                endcase
                3'd1: rectangles = 16'h0051;
                3'd2: case (turn)
                    2'd0: rectangles = 16'h0124;
                    2'd1: rectangles = 16'h0681;
                    2'd2: rectangles = 16'h0924;
                    default: rectangles = 16'h0481;
                endcase
                3'd3: case (turn)
                    2'd0: rectangles = 16'h1411;
                    2'd1: rectangles = 16'h4146;
                    2'd2: rectangles = 16'h1518;
                    default: rectangles = 16'h4540;
                endcase
                3'd4: case (turn)
                    2'd0: rectangles = 16'h1510;
                    2'd1: rectangles = 16'h4542;
                    2'd2: rectangles = 16'h1419;
                    default: rectangles = 16'h4144;
                endcase
                3'd5: case (turn)
                    2'd0: rectangles = 16'h0024;
                    2'd1: rectangles = 16'h0281;
                    2'd2: rectangles = 16'h0a24;
                    default: rectangles = 16'h0881;
                endcase
                3'd6: case (turn)
                    2'd0: rectangles = 16'h0224;
                    2'd1: rectangles = 16'h0a81;
                    2'd2: rectangles = 16'h0824;
                    default: rectangles = 16'h0081;
                endcase
                default: rectangles = 16'h0034;
            endcase
        end
    endfunction

    wire [15:0] rects = rectangles(piece, rotation);
    wire [15:0] next_cells = tetris16_cells(next_piece, 2'd0);
    wire [3:0] x_lo [0:1];
    wire [3:0] x_hi [0:1];
    wire [3:0] y_lo [0:1];
    wire [3:0] y_hi [0:1];
    wire [9:0] rect_cols [0:1];
    wire [15:0] rect_rows [0:1];
    genvar rect_id, row, col;
    generate
        for (rect_id = 0; rect_id < 2; rect_id = rect_id + 1) begin: active_rects
            // Visible placements have already passed all four collision
            // checks, so their occupied bounds fit in four unsigned bits.
            assign x_lo[rect_id] = piece_x[3:0] + {2'b00, rects[rect_id*8 +: 2]};
            assign y_lo[rect_id] = piece_y[3:0] + {2'b00, rects[rect_id*8+2 +: 2]};
            assign x_hi[rect_id] = x_lo[rect_id] + {2'b00, rects[rect_id*8+4 +: 2]};
            assign y_hi[rect_id] = y_lo[rect_id] + {2'b00, rects[rect_id*8+6 +: 2]};
            for (col = 0; col < 10; col = col + 1) begin: column_ranges
                localparam [3:0] X = col;
                assign rect_cols[rect_id][col] = (x_lo[rect_id] <= X) && (X <= x_hi[rect_id]);
            end
            for (row = 0; row < 16; row = row + 1) begin: row_ranges
                localparam [3:0] Y = row;
                assign rect_rows[rect_id][row] = active_visible &&
                    ((rect_id == 0) || (piece > 3'd1)) &&
                    (y_lo[rect_id] <= Y) && (Y <= y_hi[rect_id]);
            end
        end
        for (row = 0; row < 16; row = row + 1) begin: rows
            for (col = 0; col < 16; col = col + 1) begin: cols
                if (col < 10) begin: field
                    assign pix[row*16+col] = board[row*10+col] |
                        (rect_cols[0][col] && rect_rows[0][row]) ||
                        (rect_cols[1][col] && rect_rows[1][row]);
                end else if (col == 10) begin: divider
                    assign pix[row*16+col] = 1'b1;
                end else if ((col >= 12) && (row >= 1) && (row <= 4)) begin: preview
                    assign pix[row*16+col] =
                        (((next_cells[1:0] == col-12) && (next_cells[3:2] == row-1)) ||
                         ((next_cells[5:4] == col-12) && (next_cells[7:6] == row-1)) ||
                         ((next_cells[9:8] == col-12) && (next_cells[11:10] == row-1)) ||
                         ((next_cells[13:12] == col-12) && (next_cells[15:14] == row-1)));
                end else if ((row == 6) && (col == 12)) begin: pause_led
                    assign pix[row*16+col] = paused;
                end else if ((row == 6) && (col == 14)) begin: over_led
                    assign pix[row*16+col] = game_over;
                end else if ((row == 8) && (col >= 12)) begin: lines_low
                    assign pix[row*16+col] = lines[col-12];
                end else if ((row == 9) && (col >= 12)) begin: lines_high
                    assign pix[row*16+col] = lines[col-8];
                end else begin: blank
                    assign pix[row*16+col] = 1'b0;
                end
            end
        end
    endgenerate
endmodule
