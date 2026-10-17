`timescale 1ns/1ps
module tiny_terminal_tb;
    localparam COLUMNS=8,VISIBLE=2,HISTORY=4;
    reg clk = 0;
    always #5 clk = ~clk;
    reg reset_n = 0, in_valid = 0, scroll_up = 0, scroll_down = 0;
    reg [7:0] in_char = 0;
    wire in_ready, busy;
    wire [COLUMNS*VISIBLE*8-1:0] display_bytes;
    tiny_byte_terminal #(.COLUMNS(COLUMNS),.VISIBLE_LINES(VISIBLE),.HISTORY_LINES(HISTORY)) dut(.clk(clk),.reset_n(reset_n),.in_valid(in_valid),
        .in_ready(in_ready),.in_char(in_char),.scroll_up(scroll_up),
        .scroll_down(scroll_down),.display_bytes(display_bytes),.busy(busy));
    reg [7:0] reference_history [0:HISTORY*COLUMNS-1];
    integer reference_tail, reference_lines, reference_offset, reference_col;
    reg reference_wrap;
    integer expected_accepts = 0, observed_accepts = 0, bitmap_checks = 0;
    integer cell_repaints = 0;
    integer i, j;
    always @(posedge clk) if (reset_n && in_ready && in_valid)
        observed_accepts = observed_accepts + 1;



    task initialize_reference;
        integer k;
        begin
            for (k=0; k<HISTORY*COLUMNS; k=k+1) reference_history[k] = 32;
            reference_tail=0; reference_lines=1; reference_offset=0;
            reference_col=0; reference_wrap=0;
        end
    endtask
    task reference_newline;
        integer k, maximum;
        begin
            reference_tail=(reference_tail+1)%HISTORY;
            if(reference_lines<HISTORY) reference_lines=reference_lines+1;
            if(reference_offset>0) reference_offset=reference_offset+1;
            maximum=reference_lines>VISIBLE ? reference_lines-VISIBLE : 0;
            if(reference_offset>maximum) reference_offset=maximum;
            for(k=0;k<COLUMNS;k=k+1) reference_history[reference_tail*COLUMNS+k]=32;
            reference_col=0; reference_wrap=0;
        end
    endtask
    task reference_accept;
        input [7:0] character;
        reg [7:0] normalized;
        begin
            expected_accepts=expected_accepts+1;
            if(character==10 || character==13) reference_newline;
            else if(character==8) begin
                if(reference_wrap) begin
                    reference_wrap=0;
                    reference_history[reference_tail*COLUMNS+COLUMNS-1]=32;
                end else if(reference_col>0) begin
                    reference_col=reference_col-1;
                    reference_history[reference_tail*COLUMNS+reference_col]=32;
                end
            end else if(character>=32) begin
                normalized=character;
                if(character>=65 && character<=90) normalized=character+32;
                if(!(normalized==32 || (normalized>=97 && normalized<=122)))
                    normalized=63;
                if(reference_wrap) reference_newline;
                reference_history[reference_tail*COLUMNS+reference_col]=normalized;
                if(reference_col==COLUMNS-1) reference_wrap=1;
                else reference_col=reference_col+1;
            end
        end
    endtask
    task reference_scroll;
        input integer delta;
        integer maximum;
        begin
            maximum=reference_lines>VISIBLE ? reference_lines-VISIBLE : 0;
            reference_offset=reference_offset+delta;
            if(reference_offset<0) reference_offset=0;
            if(reference_offset>maximum) reference_offset=maximum;
        end
    endtask
    task wait_ready;
        integer limit;
        begin
            limit=0;
            while(in_ready!==1'b1) begin
                @(negedge clk);
                limit=limit+1;
                if(limit>5000) $fatal(1,"terminal timeout, state=%0d",dut.state);
            end
            if(busy!==1'b0) $fatal(1,"ready while busy");
        end
    endtask
    task check_display;
        integer row,column,line;
        reg [7:0] expected;
        begin
            if(in_ready!==1'b1) $fatal(1,"checking incomplete byte display");
            for(row=0;row<VISIBLE;row=row+1) begin
                for(column=0;column<COLUMNS;column=column+1) begin
                    expected=32;
                    if(reference_lines<VISIBLE) line=row;
                    else line=(reference_tail-(VISIBLE-1)-reference_offset+row+HISTORY*2)%HISTORY;
                    if(reference_lines>=VISIBLE || row<reference_lines)
                        expected=reference_history[line*COLUMNS+column];
                    if(display_bytes[(row*COLUMNS+column)*8+:8]!==expected)
                        $fatal(1,"ASCII display mismatch row=%0d col=%0d got=%0d expected=%0d offset=%0d",row,column,display_bytes[(row*COLUMNS+column)*8+:8],expected,reference_offset);
                end
            end
            if(observed_accepts!=expected_accepts)
                $fatal(1,"handshake loss/duplication observed=%0d expected=%0d",observed_accepts,expected_accepts);
            bitmap_checks=bitmap_checks+1;
        end
    endtask
    task send_ascii;
        input [7:0] character;
        reg was_wrap;
        integer latency;
        begin
            @(negedge clk); in_valid=1; in_char=character;
            while(in_ready!==1'b1) @(negedge clk);
            was_wrap=reference_wrap;
            @(posedge clk); reference_accept(character);
            @(negedge clk); in_valid=0;
            latency=0;
            while(in_ready!==1'b1) begin
                @(negedge clk); latency=latency+1;
                if(latency>5000) $fatal(1,"character repaint timeout");
            end
            if(character>=32 && !was_wrap && reference_offset==0) begin
                if(latency!=0) $fatal(1,"ordinary byte must update on the acceptance edge, got=%0d",latency);
                cell_repaints=cell_repaints+1;
            end
            check_display;
        end
    endtask
    task do_scroll;
        input integer delta;
        begin
            @(negedge clk);
            if(delta>0) scroll_up=1; else scroll_down=1;
            @(negedge clk); scroll_up=0; scroll_down=0;
            reference_scroll(delta);
            wait_ready; check_display;
        end
    endtask
    initial begin
        initialize_reference;
        repeat(3) @(negedge clk);
        reset_n=1;
        wait_ready; check_display;
        // Eight characters occupy exactly one row, and Enter advances only once.
        for(i=0;i<COLUMNS;i=i+1) send_ascii(97+i);
        send_ascii(10); send_ascii("z"); send_ascii(8); send_ascii("0");
        send_ascii(" "); send_ascii("A"); send_ascii("?"); send_ascii(255);
        // Every history slot is overwritten; auto-scroll remains pixel exact.
        for(i=0;i<20;i=i+1) begin send_ascii(10); send_ascii(97+(i%HISTORY)); end
        for(i=0;i<10;i=i+1) do_scroll(1);
        // Held scroll is one event, not an uncontrolled repeated scroll.
        do_scroll(-1);
        @(negedge clk); scroll_down=1;
        repeat(30) @(negedge clk);
        scroll_down=0; reference_scroll(-1); wait_ready; check_display;
        // Add while reading older history; the viewport remains stable.
        send_ascii(10); send_ascii("z");
        for(i=0;i<10;i=i+1) do_scroll(-1);
        // Stream valid may be held across a repaint without duplicate bytes.
        @(negedge clk); in_valid=1; in_char="a";
        @(posedge clk); reference_accept("a");
        @(negedge clk); in_char="b";
        while(in_ready!==1'b1) @(negedge clk);
        @(posedge clk); reference_accept("b");
        @(negedge clk); in_valid=0;
        wait_ready; check_display;
        // A scroll pulse arriving during painting must be queued.
        @(negedge clk); in_valid=1; in_char=10;
        @(posedge clk); reference_accept(10);
        @(negedge clk); in_valid=0;
        repeat(5) @(negedge clk);
        scroll_up=1;
        @(negedge clk); scroll_up=0; reference_scroll(1);
        wait_ready; check_display;
        // Asynchronous reset during painting yields a fully blank initialized screen.
        do_scroll(-1);
        @(negedge clk); in_valid=1; in_char=10;
        wait_ready;
        @(posedge clk); reference_accept(10);
        @(negedge clk); in_valid=0; reset_n=0;
        initialize_reference;
        repeat(3) @(negedge clk);
        reset_n=1;
        wait_ready; check_display;
        send_ascii(8); send_ascii(10); send_ascii("z");
        $display("TINY_TERMINAL_PASS display_checks=%0d ascii_byte_checks=%0d accepted_bytes=%0d direct_cell_updates=%0d",bitmap_checks,bitmap_checks*COLUMNS*VISIBLE,observed_accepts,cell_repaints);
        $finish;
    end
    initial begin #2000000; $fatal(1,"global byte terminal test timeout"); end
endmodule
