// Shared-font, bounded-history text terminal for a physical 64 x 64 screen.
// Pixel (x,y) is display[y*64+x].  Each text cell is 6 x 8 pixels.
// The 5 x 7 ink bits are stored; gutters are constant black.  One shared
// font decoder paints five pixels per cycle rather than duplicating a ROM
// for every displayed character.  Reset initializes the history and screen
// over bounded cycles; wait for in_ready before sending the first character.
module chat_terminal #(
    parameter HISTORY_LINES = 16
) (
    input wire clk,
    input wire reset_n,
    input wire in_valid,
    output wire in_ready,
    input wire [7:0] in_char,
    input wire scroll_up,
    input wire scroll_down,
    output wire [4095:0] display,
    output wire busy
);
    localparam HIST_BITS = $clog2(HISTORY_LINES);
    localparam HIST_WORDS = HISTORY_LINES * 10;
    localparam ADDR_BITS = $clog2(HIST_WORDS);
    localparam S_INIT = 3'd0, S_IDLE = 3'd1, S_CLEAR = 3'd2,
               S_INSERT = 3'd3, S_FETCH = 3'd4, S_PAINT = 3'd5;

    reg [2:0] state;
    reg [5:0] history [0:HIST_WORDS-1];
    reg [4:0] framebuffer [0:559];
    reg [ADDR_BITS-1:0] init_address;
    reg [HIST_BITS-1:0] tail_line;
    reg [HIST_BITS:0] stored_lines, view_offset;
    reg [3:0] cursor_col, clear_col;
    reg wrap_pending, insert_after_clear;
    reg [5:0] inserted_glyph;
    reg [2:0] paint_text_row, paint_font_row;
    reg [3:0] paint_col;
    reg [9:0] paint_word, paint_last_word;
    reg [5:0] paint_glyph;
    reg previous_up, previous_down, pending_up, pending_down;

    wire up_edge = scroll_up && !previous_up;
    wire down_edge = scroll_down && !previous_down;
    wire [HIST_BITS:0] maximum_offset =
        (stored_lines > 8) ? (stored_lines - 8) : 0;
    wire [HIST_BITS-1:0] viewport_start =
        tail_line - 7 - view_offset[HIST_BITS-1:0];
    wire [HIST_BITS-1:0] paint_line = (stored_lines < 8)
        ? paint_text_row : viewport_start + paint_text_row;
    wire [ADDR_BITS-1:0] paint_address = paint_line * 10 + paint_col;
    wire [ADDR_BITS-1:0] cursor_address = tail_line * 10 + cursor_col;
    wire [ADDR_BITS-1:0] clear_address = tail_line * 10 + clear_col;
    wire [4:0] font_pixels;

    assign busy = state != S_IDLE;
    assign in_ready = (state == S_IDLE) && !pending_up && !pending_down
                      && !up_edge && !down_edge;
    chat_font font(.glyph(paint_glyph), .row(paint_font_row), .pixels(font_pixels));

    // The display is always 4096 independently wired outputs.  Unused cell
    // spacing is black; only the 2800 possible ink pixels need storage.
    genvar x, y;
    generate
        for (y = 0; y < 64; y = y + 1) begin: screen_row
            for (x = 0; x < 64; x = x + 1) begin: screen_column
                if ((x < 60) && ((x % 6) < 5) && ((y % 8) < 7)) begin: ink
                    assign display[y*64+x] =
                        framebuffer[(y/8)*70+(x/6)*7+(y%8)][4-(x%6)];
                end else begin: gutter
                    assign display[y*64+x] = 1'b0;
                end
            end
        end
    endgenerate

    // Compact stored alphabet: lowercase letters, digits, punctuation and
    // spaces.  Uppercase input is displayed as lowercase.  Unsupported
    // printable bytes have a visible question-mark replacement.
    function [5:0] encode_char;
        input [7:0] value;
        begin
            if (value >= 8'd97 && value <= 8'd122) encode_char = value - 8'd96;
            else if (value >= 8'd65 && value <= 8'd90) encode_char = value - 8'd64;
            else if (value >= 8'd48 && value <= 8'd57) encode_char = value - 8'd21;
            else begin
                case (value)
                    8'd32: encode_char = 0;
                    8'd46: encode_char = 37; 8'd44: encode_char = 38;
                    8'd63: encode_char = 39; 8'd33: encode_char = 40;
                    8'd58: encode_char = 41; 8'd59: encode_char = 42;
                    8'd39: encode_char = 43; 8'd34: encode_char = 44;
                    8'd45: encode_char = 45; 8'd95: encode_char = 46;
                    8'd40: encode_char = 47; 8'd41: encode_char = 48;
                    8'd91: encode_char = 49; 8'd93: encode_char = 50;
                    8'd47: encode_char = 51; 8'd92: encode_char = 52;
                    8'd43: encode_char = 53; 8'd61: encode_char = 54;
                    8'd42: encode_char = 55; 8'd60: encode_char = 56;
                    8'd62: encode_char = 57; 8'd64: encode_char = 58;
                    8'd35: encode_char = 59; 8'd36: encode_char = 60;
                    8'd37: encode_char = 61; 8'd38: encode_char = 62;
                    8'd124: encode_char = 63;
                    default: encode_char = 39;
                endcase
            end
        end
    endfunction

    task begin_paint;
        begin
            paint_text_row <= 0;
            paint_col <= 0;
            paint_font_row <= 0;
            paint_word <= 0;
            paint_last_word <= 559;
            state <= S_FETCH;
        end
    endtask

    // Ordinary typing modifies one character, so repaint only its seven
    // bitmap rows.  A manually scrolled view excludes the active tail line
    // and needs no pixel writes.  Viewport changes still repaint all cells.
    task begin_paint_cell;
        input [3:0] column;
        reg [2:0] visible_row;
        reg [9:0] first_word;
        begin
            if (view_offset == 0) begin
                visible_row = (stored_lines < 8) ? tail_line[2:0] : 3'd7;
                first_word = (visible_row * 10 + column) * 7;
                paint_text_row <= visible_row;
                paint_col <= column;
                paint_font_row <= 0;
                paint_word <= first_word;
                paint_last_word <= first_word + 6;
                state <= S_FETCH;
            end
        end
    endtask

    task begin_new_line;
        input keep_character;
        input [5:0] character;
        begin
            tail_line <= tail_line + 1'b1;
            if (stored_lines < HISTORY_LINES) stored_lines <= stored_lines + 1'b1;
            // Keep a manually scrolled view stable while appending lines.
            // Once the oldest line is overwritten, clamp to retained history.
            if (view_offset != 0) begin
                if (stored_lines < HISTORY_LINES) begin
                    if (stored_lines >= 8 && view_offset < stored_lines - 7)
                        view_offset <= view_offset + 1'b1;
                end else if (view_offset < HISTORY_LINES - 8)
                    view_offset <= view_offset + 1'b1;
            end
            cursor_col <= 0;
            wrap_pending <= 0;
            clear_col <= 0;
            insert_after_clear <= keep_character;
            inserted_glyph <= character;
            state <= S_CLEAR;
        end
    endtask

    always @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= S_INIT;
            init_address <= 0;
            tail_line <= 0;
            stored_lines <= 1;
            view_offset <= 0;
            cursor_col <= 0;
            clear_col <= 0;
            wrap_pending <= 0;
            insert_after_clear <= 0;
            inserted_glyph <= 0;
            paint_text_row <= 0;
            paint_col <= 0;
            paint_font_row <= 0;
            paint_word <= 0;
            paint_last_word <= 559;
            paint_glyph <= 0;
            previous_up <= 0;
            previous_down <= 0;
            pending_up <= 0;
            pending_down <= 0;
        end else begin
            previous_up <= scroll_up;
            previous_down <= scroll_down;
            pending_up <= pending_up || up_edge;
            pending_down <= pending_down || down_edge;
            case (state)
                S_INIT: begin
                    history[init_address] <= 0;
                    if (init_address == HIST_WORDS - 1) begin_paint;
                    else init_address <= init_address + 1'b1;
                end
                S_IDLE: begin
                    if (pending_up || up_edge) begin
                        pending_up <= 0;
                        if (view_offset < maximum_offset) begin
                            view_offset <= view_offset + 1'b1;
                            begin_paint;
                        end
                    end else if (pending_down || down_edge) begin
                        pending_down <= 0;
                        if (view_offset != 0) begin
                            view_offset <= view_offset - 1'b1;
                            begin_paint;
                        end
                    end else if (in_valid && in_ready) begin
                        if (in_char == 10 || in_char == 13) begin
                            begin_new_line(1'b0, 6'd0);
                        end else if (in_char == 8) begin
                            if (wrap_pending) begin
                                history[cursor_address] <= 0;
                                wrap_pending <= 0;
                                begin_paint_cell(cursor_col);
                            end else if (cursor_col != 0) begin
                                history[cursor_address - 1'b1] <= 0;
                                cursor_col <= cursor_col - 1'b1;
                                begin_paint_cell(cursor_col - 1'b1);
                            end
                        end else if (in_char >= 32) begin
                            if (wrap_pending) begin_new_line(1'b1, encode_char(in_char));
                            else begin
                                history[cursor_address] <= encode_char(in_char);
                                if (cursor_col == 9) wrap_pending <= 1;
                                else cursor_col <= cursor_col + 1'b1;
                                begin_paint_cell(cursor_col);
                            end
                        end
                    end
                end
                S_CLEAR: begin
                    history[clear_address] <= 0;
                    if (clear_col == 9) begin
                        if (insert_after_clear) state <= S_INSERT;
                        else begin_paint;
                    end else clear_col <= clear_col + 1'b1;
                end
                S_INSERT: begin
                    history[tail_line * 10] <= inserted_glyph;
                    cursor_col <= 1;
                    begin_paint;
                end
                S_FETCH: begin
                    if (stored_lines < 8 && paint_text_row >= stored_lines)
                        paint_glyph <= 0;
                    else paint_glyph <= history[paint_address];
                    state <= S_PAINT;
                end
                S_PAINT: begin
                    framebuffer[paint_word] <= font_pixels;
                    if (paint_word == paint_last_word) state <= S_IDLE;
                    else begin
                        paint_word <= paint_word + 1'b1;
                        if (paint_font_row == 6) begin
                            paint_font_row <= 0;
                            if (paint_col == 9) begin
                                paint_col <= 0;
                                paint_text_row <= paint_text_row + 1'b1;
                            end else paint_col <= paint_col + 1'b1;
                            state <= S_FETCH;
                        end else paint_font_row <= paint_font_row + 1'b1;
                    end
                end
                default: state <= S_INIT;
            endcase
        end
    end
endmodule
