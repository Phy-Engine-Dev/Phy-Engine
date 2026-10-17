// Synthesizable 10-column, 16-row Tetris game with a 16x16 complete display.
// Controls: 0 clockwise, 1 soft drop, 2 left, 3 right, 4 hard drop,
//           5 pause/resume, 6 start/restart. Buttons act on rising edges;
// holding soft drop accelerates the ordinary gravity timer.
module tetris16_core #(
    parameter integer GRAVITY_CYCLES = 32,
    parameter integer SOFT_DROP_CYCLES = 4
) (
    input clk,
    input rst_n,
    input [6:0] in,
    input [3:0] random_bits,
    output [255:0] pix,
    output reg game_over,
    output reg paused,
    output reg [7:0] lines
);
    `include "tetris16_shapes.vh"

    localparam [3:0] INIT_ACTIVE = 4'd0;
    localparam [3:0] INIT_NEXT = 4'd1;
    localparam [3:0] SPAWN = 4'd2;
    localparam [3:0] PLAY = 4'd3;
    localparam [3:0] DROP = 4'd4;
    localparam [3:0] LOCK = 4'd5;
    localparam [3:0] CHECK_ROW = 4'd6;
    localparam [3:0] CLEAR_ROW = 4'd7;
    localparam [3:0] PROMOTE = 4'd8;
    localparam [3:0] OVER = 4'd9;
    localparam [3:0] EVALUATE = 4'd10;
    localparam integer GRAVITY_LIMIT = (GRAVITY_CYCLES < 1) ? 1 : GRAVITY_CYCLES;
    localparam integer SOFT_CYCLES = (SOFT_DROP_CYCLES < 1) ? 1 : SOFT_DROP_CYCLES;
    localparam integer TIMER_LIMIT = (GRAVITY_LIMIT > SOFT_CYCLES) ? GRAVITY_LIMIT : SOFT_CYCLES;
    localparam integer TIMER_WIDTH = (TIMER_LIMIT <= 1) ? 1 : $clog2(TIMER_LIMIT);

    // Row-major locked cells. Keeping this as a flat vector also permits
    // a HDL oracle to inspect the game independently of display decoration.
    reg [159:0] board;
    reg [3:0] state;
    reg [2:0] piece;
    reg [2:0] next_piece;
    reg [1:0] rotation;
    reg signed [5:0] piece_x;
    reg [4:0] piece_y;
    reg [6:0] previous_in;
    reg [TIMER_WIDTH-1:0] gravity_count;
    reg [1:0] lock_cell;
    reg [3:0] scan_row;
    reg signed [5:0] eval_x;
    reg [4:0] eval_y;
    reg [1:0] eval_rotation;
    reg [1:0] eval_cell;
    reg [2:0] pending_action;
    reg pending_drop;

    wire [6:0] pressed = in & ~previous_in;
    wire random_valid = (random_bits < 4'd14);
    wire [3:0] random_reduced = (random_bits >= 4'd7) ? random_bits - 4'd7 : random_bits;
    wire [2:0] random_piece = random_reduced[2:0];
    wire gravity_due = in[1] ? (gravity_count >= SOFT_CYCLES-1) :
                                            (gravity_count >= GRAVITY_LIMIT-1);
    wire active_visible = (state == PLAY) || (state == DROP) || (state == LOCK) ||
                          ((state == EVALUATE) && (pending_action != CHECK_SPAWN));

    // One collision datapath is shared by movement, rotation, gravity, hard
    // drop and spawn. Busy FSM phases need no user movement candidate.
    reg signed [5:0] candidate_x;
    reg [4:0] candidate_y;
    reg [1:0] candidate_rotation;
    reg [2:0] action;
    localparam [2:0] NO_ACTION = 3'd0;
    localparam [2:0] MOVE = 3'd1;
    localparam [2:0] TURN = 3'd2;
    localparam [2:0] FALL = 3'd3;
    localparam [2:0] HARD_DROP = 3'd4;
    localparam [2:0] CHECK_SPAWN = 3'd5;

    always @* begin
        candidate_x = piece_x;
        candidate_y = piece_y;
        candidate_rotation = rotation;
        action = NO_ACTION;
        if (state == DROP) begin
            candidate_y = piece_y + 5'd1;
            action = FALL;
        end else if (state == PLAY) begin
            if (pressed[4]) begin
                action = HARD_DROP;
            end else if (pressed[0]) begin
                candidate_rotation = rotation + 2'd1;
                action = TURN;
            end else if (pressed[2]) begin
                candidate_x = piece_x - 6'sd1;
                action = MOVE;
            end else if (pressed[3]) begin
                candidate_x = piece_x + 6'sd1;
                action = MOVE;
            end else if (pressed[1] || gravity_due) begin
                candidate_y = piece_y + 5'd1;
                action = FALL;
            end
        end
    end

    wire collision;
    tetris16_collision placement (
        .board(board), .piece(piece), .rotation(eval_rotation), .cell_id(eval_cell),
        .piece_x(eval_x), .piece_y(eval_y), .collision(collision)
    );

    wire [15:0] cells = tetris16_cells(piece, rotation);
    wire [3:0] lock_offset = cells[lock_cell*4 +: 4];
    wire signed [5:0] lock_x = piece_x + $signed({4'b0000, lock_offset[1:0]});
    wire [5:0] lock_y = {1'b0, piece_y} + {4'b0000, lock_offset[3:2]};
    wire [15:0] selected_full_rows;
    wire row_full = |selected_full_rows;

    // Whole-row writes share an enable for each ten-bit register bank.
    // Static row-full reductions avoid a ten-wide variable row read.
    wire [9:0] lock_cols;
    wire board_step = !paused && !pressed[5];
    genvar board_row, board_col;
    generate
        for (board_row = 0; board_row < 16; board_row = board_row + 1) begin: board_rows
            localparam [5:0] CELL_Y = board_row;
            localparam [3:0] ROW_ID = board_row;
            wire [9:0] above_row;
            if (board_row == 0) begin: empty_above
                assign above_row = 10'd0;
            end else begin: occupied_above
                assign above_row = board[(board_row-1)*10 +: 10];
            end
            wire [9:0] current_row = board[board_row*10 +: 10];
            assign selected_full_rows[board_row] = (scan_row == ROW_ID) && (&current_row);
            for (board_col = 0; board_col < 10; board_col = board_col + 1) begin: board_cols
                if (board_row == 0) begin: column_decode
                    localparam signed [5:0] CELL_X = board_col;
                    assign lock_cols[board_col] = (lock_x == CELL_X);
                end
            end
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) board[board_row*10 +: 10] <= 10'd0;
                else if (pressed[6]) board[board_row*10 +: 10] <= 10'd0;
                else if (board_step) begin
                    if ((state == CLEAR_ROW) && (ROW_ID <= scan_row))
                        board[board_row*10 +: 10] <= above_row;
                    else if ((state == LOCK) && (lock_y == CELL_Y))
                        board[board_row*10 +: 10] <= current_row | lock_cols;
                end
            end
        end
    endgenerate

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= INIT_ACTIVE;
            piece <= 3'd0;
            next_piece <= 3'd1;
            rotation <= 2'd0;
            piece_x <= 6'sd3;
            piece_y <= 5'd0;
            previous_in <= 7'd0;
            gravity_count <= {TIMER_WIDTH{1'b0}};
            lock_cell <= 2'd0;
            scan_row <= 4'd15;
            eval_x <= 6'sd3;
            eval_y <= 5'd0;
            eval_rotation <= 2'd0;
            eval_cell <= 2'd0;
            pending_action <= NO_ACTION;
            pending_drop <= 1'b0;
            game_over <= 1'b0;
            paused <= 1'b0;
            lines <= 8'd0;
        end else begin
            previous_in <= in;
            if (pressed[6]) begin
                state <= INIT_ACTIVE;
                piece <= 3'd0;
                next_piece <= 3'd1;
                rotation <= 2'd0;
                piece_x <= 6'sd3;
                piece_y <= 5'd0;
                gravity_count <= {TIMER_WIDTH{1'b0}};
                lock_cell <= 2'd0;
                scan_row <= 4'd15;
                eval_x <= 6'sd3;
                eval_y <= 5'd0;
                eval_rotation <= 2'd0;
                eval_cell <= 2'd0;
                pending_action <= NO_ACTION;
                pending_drop <= 1'b0;
                game_over <= 1'b0;
                paused <= 1'b0;
                lines <= 8'd0;
            end else if (pressed[5] && !game_over) begin
                paused <= ~paused;
            end else if (!paused) begin
                case (state)
                    INIT_ACTIVE: begin
                        if (random_valid) begin
                            piece <= random_piece;
                            state <= INIT_NEXT;
                        end
                    end
                    INIT_NEXT: begin
                        if (random_valid) begin
                            next_piece <= random_piece;
                            state <= SPAWN;
                        end
                    end
                    SPAWN: begin
                        eval_x <= piece_x;
                        eval_y <= piece_y;
                        eval_rotation <= rotation;
                        eval_cell <= 2'd0;
                        pending_action <= CHECK_SPAWN;
                        pending_drop <= 1'b0;
                        state <= EVALUATE;
                    end
                    PLAY: begin
                        if (action == HARD_DROP) begin
                            gravity_count <= {TIMER_WIDTH{1'b0}};
                            state <= DROP;
                        end else begin
                            if (action != NO_ACTION) begin
                                eval_x <= candidate_x;
                                eval_y <= candidate_y;
                                eval_rotation <= candidate_rotation;
                                eval_cell <= 2'd0;
                                pending_action <= action;
                                pending_drop <= 1'b0;
                                state <= EVALUATE;
                            end
                            if (action == FALL) gravity_count <= {TIMER_WIDTH{1'b0}};
                            else if (!gravity_due) gravity_count <= gravity_count + 1'b1;
                        end
                    end
                    DROP: begin
                        eval_x <= candidate_x;
                        eval_y <= candidate_y;
                        eval_rotation <= candidate_rotation;
                        eval_cell <= 2'd0;
                        pending_action <= FALL;
                        pending_drop <= 1'b1;
                        state <= EVALUATE;
                    end
                    EVALUATE: begin
                        if (collision) begin
                            if (pending_action == CHECK_SPAWN) begin
                                game_over <= 1'b1;
                                state <= OVER;
                            end else if (pending_action == FALL) begin
                                lock_cell <= 2'd0;
                                state <= LOCK;
                            end else begin
                                state <= PLAY;
                            end
                        end else if (eval_cell == 2'd3) begin
                            if (pending_action != CHECK_SPAWN) begin
                                piece_x <= eval_x;
                                piece_y <= eval_y;
                                rotation <= eval_rotation;
                            end
                            if (pending_drop) state <= DROP;
                            else state <= PLAY;
                        end else begin
                            eval_cell <= eval_cell + 2'd1;
                        end
                    end
                    LOCK: begin
                        // A single cell write per cycle shares the board decoder.
                        if (lock_cell == 2'd3) begin
                            scan_row <= 4'd15;
                            state <= CHECK_ROW;
                        end else begin
                            lock_cell <= lock_cell + 2'd1;
                        end
                    end
                    CHECK_ROW: begin
                        if (row_full) begin
                            state <= CLEAR_ROW;
                        end else if (scan_row == 4'd0) begin
                            state <= PROMOTE;
                        end else begin
                            scan_row <= scan_row - 4'd1;
                        end
                    end
                    CLEAR_ROW: begin
                        // Every row above the cleared one falls once. Scan the
                        // same row again because another full row can fall in.
                        if (lines != 8'hff) lines <= lines + 8'd1;
                        state <= CHECK_ROW;
                    end
                    PROMOTE: begin
                        if (random_valid) begin
                            piece <= next_piece;
                            next_piece <= random_piece;
                            rotation <= 2'd0;
                            piece_x <= 6'sd3;
                            piece_y <= 5'd0;
                            gravity_count <= {TIMER_WIDTH{1'b0}};
                            state <= SPAWN;
                        end
                    end
                    OVER: begin
                        state <= OVER;
                    end
                    default: begin
                        state <= INIT_ACTIVE;
                    end
                endcase
            end
        end
    end

    tetris16_display display (
        .board(board), .piece(piece), .rotation(rotation), .piece_x(piece_x), .piece_y(piece_y),
        .next_piece(next_piece), .active_visible(active_visible), .game_over(game_over),
        .paused(paused), .lines(lines), .pix(pix)
    );
endmodule
