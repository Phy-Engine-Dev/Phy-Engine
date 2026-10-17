// ASCII byte terminal.  No font conversion or pixel framebuffer is present.
// Native Eight Bit Displays show byte lanes in row-major order (8 x 4 by default).
// Five-bit history/visible banks store lowercase letters, space, and '?' only;
// the constant ASCII upper bits are reconstructed at the output pins.
module chat_byte_terminal #(
    parameter COLUMNS = 8,
    parameter VISIBLE_LINES = 4,
    parameter HISTORY_LINES = 8
) (
    input wire clk,
    input wire reset_n,
    input wire in_valid,
    output wire in_ready,
    input wire [7:0] in_char,
    input wire scroll_up,
    input wire scroll_down,
    output wire [COLUMNS*VISIBLE_LINES*8-1:0] display_bytes,
    output wire busy
);
    localparam HIST_BITS = $clog2(HISTORY_LINES);
    localparam HIST_WORDS = HISTORY_LINES * COLUMNS;
    localparam VISIBLE_WORDS = VISIBLE_LINES * COLUMNS;
    localparam COL_BITS = $clog2(COLUMNS);
    localparam ROW_BITS = $clog2(VISIBLE_LINES);
    localparam CELL_BITS = $clog2(VISIBLE_WORDS);
    localparam ADDR_BITS = $clog2(HIST_WORDS);
    localparam S_INIT=0,S_IDLE=1,S_CLEAR=2,S_INSERT=3,S_REDRAW=4;

    reg [2:0] state;
    reg [4:0] history [0:HIST_WORDS-1];
    reg [4:0] visible [0:VISIBLE_WORDS-1];
    reg [ADDR_BITS-1:0] init_address;
    reg [HIST_BITS-1:0] tail_line;
    reg [HIST_BITS:0] stored_lines,view_offset;
    reg [COL_BITS-1:0] cursor_col,clear_col,redraw_col;
    reg [ROW_BITS-1:0] redraw_row;
    reg [CELL_BITS-1:0] redraw_cell;
    reg wrap_pending,insert_after_clear;
    reg [4:0] inserted_character;
    reg previous_up,previous_down,pending_up,pending_down;
    reg history_write,visible_write;
    reg [ADDR_BITS-1:0] history_write_address;
    reg [CELL_BITS-1:0] visible_write_address;
    reg [4:0] history_write_data,visible_write_data;

    wire up_edge=scroll_up && !previous_up;
    wire down_edge=scroll_down && !previous_down;
    wire [HIST_BITS:0] maximum_offset=(stored_lines>VISIBLE_LINES) ? stored_lines-VISIBLE_LINES : 0;
    wire [HIST_BITS-1:0] viewport_start=tail_line-(VISIBLE_LINES-1)-view_offset[HIST_BITS-1:0];
    wire [HIST_BITS-1:0] redraw_line=(stored_lines<VISIBLE_LINES) ? redraw_row : viewport_start+redraw_row;
    wire [ADDR_BITS-1:0] redraw_address=redraw_line*COLUMNS+redraw_col;
    wire [ADDR_BITS-1:0] cursor_address=tail_line*COLUMNS+cursor_col;
    wire [ADDR_BITS-1:0] clear_address=tail_line*COLUMNS+clear_col;
    wire [CELL_BITS-1:0] visible_cursor=((stored_lines<VISIBLE_LINES) ? tail_line*COLUMNS : ((VISIBLE_LINES-1)*COLUMNS))+cursor_col;

    assign busy=state!=S_IDLE;
    assign in_ready=state==S_IDLE && !pending_up && !pending_down && !up_edge && !down_edge;
    genvar byte_cell;
    generate for(byte_cell=0;byte_cell<VISIBLE_WORDS;byte_cell=byte_cell+1) begin: ascii_cells
        assign display_bytes[byte_cell*8+:5]=visible[byte_cell];
        assign display_bytes[byte_cell*8+5]=1'b1;
        assign display_bytes[byte_cell*8+6]=(visible[byte_cell]!=0 && visible[byte_cell]!=31);
        assign display_bytes[byte_cell*8+7]=1'b0;
    end endgenerate

    function [4:0] encode;
        input [7:0] character;
        begin
            if(character>=97 && character<=122) encode=character-96;
            else if(character>=65 && character<=90) encode=character-64;
            else if(character==32) encode=0;
            else encode=31;
        end
    endfunction

    // Each bank has exactly one shared write port.  Keeping the storage in
    // ordinary clocked processes lets Yosys retain memories until memory_map;
    // per-state indexed assignments in an asynchronous-reset process would
    // instead create several independent data-selection cones per word.
    always @* begin
        history_write=0;history_write_address=0;history_write_data=0;
        visible_write=0;visible_write_address=0;visible_write_data=0;
        case(state)
            S_INIT:begin history_write=1;history_write_address=init_address;end
            S_CLEAR:begin history_write=1;history_write_address=clear_address;end
            S_INSERT:begin
                history_write=1;history_write_address=tail_line*COLUMNS;
                history_write_data=inserted_character;
            end
            S_IDLE:if(in_valid && in_ready) begin
                if(in_char==8) begin
                    if(wrap_pending || cursor_col!=0) begin
                        history_write=1;
                        history_write_address=wrap_pending ? cursor_address : cursor_address-1'b1;
                        visible_write=view_offset==0;
                        visible_write_address=wrap_pending ? visible_cursor : visible_cursor-1'b1;
                    end
                end else if(in_char>=32 && !wrap_pending) begin
                    history_write=1;history_write_address=cursor_address;
                    history_write_data=encode(in_char);
                    visible_write=view_offset==0;visible_write_address=visible_cursor;
                    visible_write_data=encode(in_char);
                end
            end
            S_REDRAW:begin
                visible_write=1;visible_write_address=redraw_cell;
                if(!(stored_lines<VISIBLE_LINES && redraw_row>=stored_lines))
                    visible_write_data=history[redraw_address];
            end
            default:begin end
        endcase
    end
    always @(posedge clk) begin
        if(reset_n && history_write) history[history_write_address]<=history_write_data;
        if(reset_n && visible_write) visible[visible_write_address]<=visible_write_data;
    end

    task begin_redraw;
        begin
            redraw_row<=0;redraw_col<=0;redraw_cell<=0;state<=S_REDRAW;
        end
    endtask
    task begin_new_line;
        input keep_character;
        input [4:0] character;
        begin
            tail_line<=tail_line+1'b1;
            if(stored_lines<HISTORY_LINES) stored_lines<=stored_lines+1'b1;
            if(view_offset!=0) begin
                if(stored_lines<HISTORY_LINES) begin
                    if(stored_lines>=VISIBLE_LINES && view_offset<stored_lines-(VISIBLE_LINES-1))
                        view_offset<=view_offset+1'b1;
                end else if(view_offset<HISTORY_LINES-VISIBLE_LINES) view_offset<=view_offset+1'b1;
            end
            cursor_col<=0;wrap_pending<=0;clear_col<=0;
            insert_after_clear<=keep_character;inserted_character<=character;state<=S_CLEAR;
        end
    endtask

    always @(posedge clk or negedge reset_n) begin
        if(!reset_n) begin
            state<=S_INIT;init_address<=0;tail_line<=0;stored_lines<=1;view_offset<=0;
            cursor_col<=0;clear_col<=0;redraw_col<=0;redraw_row<=0;redraw_cell<=0;
            wrap_pending<=0;insert_after_clear<=0;inserted_character<=0;
            previous_up<=0;previous_down<=0;pending_up<=0;pending_down<=0;
        end else begin
            previous_up<=scroll_up;previous_down<=scroll_down;
            pending_up<=pending_up || up_edge;pending_down<=pending_down || down_edge;
            case(state)
                S_INIT:begin
                    if(init_address==HIST_WORDS-1) begin_redraw;
                    else init_address<=init_address+1'b1;
                end
                S_IDLE:begin
                    if(pending_up || up_edge) begin
                        pending_up<=0;
                        if(view_offset<maximum_offset) begin view_offset<=view_offset+1'b1;begin_redraw;end
                    end else if(pending_down || down_edge) begin
                        pending_down<=0;
                        if(view_offset!=0) begin view_offset<=view_offset-1'b1;begin_redraw;end
                    end else if(in_valid && in_ready) begin
                        if(in_char==10 || in_char==13) begin_new_line(0,0);
                        else if(in_char==8) begin
                            if(wrap_pending) begin
                                wrap_pending<=0;
                            end else if(cursor_col!=0) begin
                                cursor_col<=cursor_col-1'b1;
                            end
                        end else if(in_char>=32) begin
                            if(wrap_pending) begin_new_line(1,encode(in_char));
                            else begin
                                if(cursor_col==COLUMNS-1) wrap_pending<=1;
                                else cursor_col<=cursor_col+1'b1;
                            end
                        end
                    end
                end
                S_CLEAR:begin
                    if(clear_col==COLUMNS-1) begin
                        if(insert_after_clear) state<=S_INSERT;else begin_redraw;
                    end else clear_col<=clear_col+1'b1;
                end
                S_INSERT:begin cursor_col<=1;begin_redraw;end
                S_REDRAW:begin
                    if(redraw_cell==VISIBLE_WORDS-1) state<=S_IDLE;
                    else begin
                        redraw_cell<=redraw_cell+1'b1;
                        if(redraw_col==COLUMNS-1) begin redraw_col<=0;redraw_row<=redraw_row+1'b1;end
                        else redraw_col<=redraw_col+1'b1;
                    end
                end
                default:state<=S_INIT;
            endcase
        end
    end
endmodule
