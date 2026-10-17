`timescale 1ns/1ps
module chat_terminal_tb;
    reg clk = 0;
    always #5 clk = ~clk;
    reg reset_n = 0, in_valid = 0, scroll_up = 0, scroll_down = 0;
    reg [7:0] in_char = 0;
    wire in_ready, busy;
    wire [4095:0] display;
    chat_terminal dut(.clk(clk),.reset_n(reset_n),.in_valid(in_valid),
        .in_ready(in_ready),.in_char(in_char),.scroll_up(scroll_up),
        .scroll_down(scroll_down),.display(display),.busy(busy));
    reg [7:0] reference_history [0:159];
    integer reference_tail, reference_lines, reference_offset, reference_col;
    reg reference_wrap;
    integer expected_accepts = 0, observed_accepts = 0, bitmap_checks = 0;
    integer cell_repaints = 0;
    integer i, j;
    always @(posedge clk) if (reset_n && in_ready && in_valid)
        observed_accepts = observed_accepts + 1;

    function [34:0] reference_glyph;
        input [7:0] character;
        begin
            case (character)
                8'd32: reference_glyph = 35'b00000000000000000000000000000000000;
                8'd97: reference_glyph = 35'b00000000000111000001011111000101111;
                8'd98: reference_glyph = 35'b10000100001011011001100011000111110;
                8'd99: reference_glyph = 35'b00000000000111010000100001000101110;
                8'd100: reference_glyph = 35'b00001000010110110011100011000101111;
                8'd101: reference_glyph = 35'b00000000000111010001111111000001110;
                8'd102: reference_glyph = 35'b00110010010100011100010000100001000;
                8'd103: reference_glyph = 35'b00000011111000110001011110000101110;
                8'd104: reference_glyph = 35'b10000100001011011001100011000110001;
                8'd105: reference_glyph = 35'b00100000000110000100001000010001110;
                8'd106: reference_glyph = 35'b00010000000011000010000101001001100;
                8'd107: reference_glyph = 35'b10000100001001010100110001010010010;
                8'd108: reference_glyph = 35'b01100001000010000100001000010001110;
                8'd109: reference_glyph = 35'b00000000001101010101101011010110101;
                8'd110: reference_glyph = 35'b00000000001011011001100011000110001;
                8'd111: reference_glyph = 35'b00000000000111010001100011000101110;
                8'd112: reference_glyph = 35'b00000111101000110001111101000010000;
                8'd113: reference_glyph = 35'b00000011111000110001011110000100001;
                8'd114: reference_glyph = 35'b00000000001011011001100001000010000;
                8'd115: reference_glyph = 35'b00000000000111110000011100000111110;
                8'd116: reference_glyph = 35'b01000010001110001000010000100100110;
                8'd117: reference_glyph = 35'b00000000001000110001100011001101101;
                8'd118: reference_glyph = 35'b00000000001000110001100010101000100;
                8'd119: reference_glyph = 35'b00000000001000110001101011010101010;
                8'd120: reference_glyph = 35'b00000000001000101010001000101010001;
                8'd121: reference_glyph = 35'b00000100011000110001011110000101110;
                8'd122: reference_glyph = 35'b00000000001111100010001000100011111;
                8'd48: reference_glyph = 35'b01110100011001110101110011000101110;
                8'd49: reference_glyph = 35'b00100011000010000100001000010001110;
                8'd50: reference_glyph = 35'b01110100010000100010001000100011111;
                8'd51: reference_glyph = 35'b11110000010000101110000010000111110;
                8'd52: reference_glyph = 35'b00010001100101010010111110001000010;
                8'd53: reference_glyph = 35'b11111100001000011110000010000111110;
                8'd54: reference_glyph = 35'b01110100001000011110100011000101110;
                8'd55: reference_glyph = 35'b11111000010001000100010000100001000;
                8'd56: reference_glyph = 35'b01110100011000101110100011000101110;
                8'd57: reference_glyph = 35'b01110100011000101111000010000101110;
                8'd46: reference_glyph = 35'b00000000000000000000000000011000110;
                8'd44: reference_glyph = 35'b00000000000000000000001100010001000;
                8'd63: reference_glyph = 35'b01110100010000100010001000000000100;
                8'd33: reference_glyph = 35'b00100001000010000100001000000000100;
                8'd58: reference_glyph = 35'b00000001100011000000001100011000000;
                8'd59: reference_glyph = 35'b00000001100011000000001100010001000;
                8'd39: reference_glyph = 35'b00100001000100000000000000000000000;
                8'd34: reference_glyph = 35'b01010010101010000000000000000000000;
                8'd45: reference_glyph = 35'b00000000000000011111000000000000000;
                8'd95: reference_glyph = 35'b00000000000000000000000000000011111;
                8'd40: reference_glyph = 35'b00010001000100001000010000010000010;
                8'd41: reference_glyph = 35'b01000001000001000010000100010001000;
                8'd91: reference_glyph = 35'b01110010000100001000010000100001110;
                8'd93: reference_glyph = 35'b01110000100001000010000100001001110;
                8'd47: reference_glyph = 35'b00001000100001000100010000100010000;
                8'd92: reference_glyph = 35'b10000010000100000100000100001000001;
                8'd43: reference_glyph = 35'b00000001000010011111001000010000000;
                8'd61: reference_glyph = 35'b00000000001111100000111110000000000;
                8'd42: reference_glyph = 35'b00000101010111011111011101010100000;
                8'd60: reference_glyph = 35'b00010001000100010000010000010000010;
                8'd62: reference_glyph = 35'b01000001000001000001000100010001000;
                8'd64: reference_glyph = 35'b01110100011011110101101111000001110;
                8'd35: reference_glyph = 35'b01010010101111101010111110101001010;
                8'd36: reference_glyph = 35'b00100011111010001110001011111000100;
                8'd37: reference_glyph = 35'b11001110100001000100010000101110011;
                8'd38: reference_glyph = 35'b01100100101010001000101011001001101;
                8'd124: reference_glyph = 35'b00100001000010000100001000010000100;
                default: reference_glyph = 35'b01110100010000100010001000000000100;
            endcase
        end
    endfunction

    task initialize_reference;
        integer k;
        begin
            for (k=0; k<160; k=k+1) reference_history[k] = 32;
            reference_tail=0; reference_lines=1; reference_offset=0;
            reference_col=0; reference_wrap=0;
        end
    endtask
    task reference_newline;
        integer k, maximum;
        begin
            reference_tail=(reference_tail+1)%16;
            if(reference_lines<16) reference_lines=reference_lines+1;
            if(reference_offset>0) reference_offset=reference_offset+1;
            maximum=reference_lines>8 ? reference_lines-8 : 0;
            if(reference_offset>maximum) reference_offset=maximum;
            for(k=0;k<10;k=k+1) reference_history[reference_tail*10+k]=32;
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
                    reference_history[reference_tail*10+9]=32;
                end else if(reference_col>0) begin
                    reference_col=reference_col-1;
                    reference_history[reference_tail*10+reference_col]=32;
                end
            end else if(character>=32) begin
                normalized=character;
                if(character>=65 && character<=90) normalized=character+32;
                if(character>126 || character==96 || character==94 || character==123 || character==125 || character==126)
                    normalized=63;
                if(reference_wrap) reference_newline;
                reference_history[reference_tail*10+reference_col]=normalized;
                if(reference_col==9) reference_wrap=1;
                else reference_col=reference_col+1;
            end
        end
    endtask
    task reference_scroll;
        input integer delta;
        integer maximum;
        begin
            maximum=reference_lines>8 ? reference_lines-8 : 0;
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
    task check_bitmap;
        integer px,py,line,slot;
        reg expected;
        reg [34:0] glyph;
        begin
            if(in_ready!==1'b1) $fatal(1,"checking incomplete framebuffer");
            for(py=0;py<64;py=py+1) begin
                for(px=0;px<64;px=px+1) begin
                    expected=0;
                    if(px<60 && px%6<5 && py%8<7) begin
                        if(reference_lines<8) line=py/8;
                        else line=(reference_tail-7-reference_offset+py/8+32)%16;
                        if(reference_lines>=8 || py/8<reference_lines) begin
                            slot=line*10+px/6;
                            glyph=reference_glyph(reference_history[slot]);
                            expected=glyph[(6-(py%8))*5+4-(px%6)];
                        end
                    end
                    if(display[py*64+px]!==expected)
                        $fatal(1,"pixel mismatch at (%0d,%0d), got=%b expected=%b line=%0d offset=%0d",px,py,display[py*64+px],expected,reference_tail,reference_offset);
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
                if(latency!=8) $fatal(1,"changed cell must take eight cycles, got=%0d",latency);
                cell_repaints=cell_repaints+1;
            end
            check_bitmap;
        end
    endtask
    task do_scroll;
        input integer delta;
        begin
            @(negedge clk);
            if(delta>0) scroll_up=1; else scroll_down=1;
            @(negedge clk); scroll_up=0; scroll_down=0;
            reference_scroll(delta);
            wait_ready; check_bitmap;
        end
    endtask
    initial begin
        initialize_reference;
        repeat(3) @(negedge clk);
        reset_n=1;
        wait_ready; check_bitmap;
        // Ten characters occupy exactly one row, and Enter advances only once.
        for(i=0;i<10;i=i+1) send_ascii(97+i);
        send_ascii(10); send_ascii("z"); send_ascii(8); send_ascii("0");
        send_ascii(" "); send_ascii("A"); send_ascii("?"); send_ascii(255);
        // Every history slot is overwritten; auto-scroll remains pixel exact.
        for(i=0;i<20;i=i+1) begin send_ascii(10); send_ascii(97+(i%16)); end
        for(i=0;i<10;i=i+1) do_scroll(1);
        // Held scroll is one event, not an uncontrolled repeated scroll.
        do_scroll(-1);
        @(negedge clk); scroll_down=1;
        repeat(30) @(negedge clk);
        scroll_down=0; reference_scroll(-1); wait_ready; check_bitmap;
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
        wait_ready; check_bitmap;
        // A scroll pulse arriving during painting must be queued.
        @(negedge clk); in_valid=1; in_char="c";
        @(posedge clk); reference_accept("c");
        @(negedge clk); in_valid=0;
        repeat(5) @(negedge clk);
        scroll_up=1;
        @(negedge clk); scroll_up=0; reference_scroll(1);
        wait_ready; check_bitmap;
        // Asynchronous reset during painting yields a fully blank initialized screen.
        do_scroll(-1);
        @(negedge clk); in_valid=1; in_char="d";
        wait_ready;
        @(posedge clk); reference_accept("d");
        @(negedge clk); in_valid=0; reset_n=0;
        initialize_reference;
        repeat(3) @(negedge clk);
        reset_n=1;
        wait_ready; check_bitmap;
        send_ascii(8); send_ascii(10); send_ascii("z");
        $display("CHAT_TERMINAL_PASS bitmap_checks=%0d pixel_checks=%0d accepted_bytes=%0d cell_repaints_eight_cycles=%0d",bitmap_checks,bitmap_checks*4096,observed_accepts,cell_repaints);
        $finish;
    end
    initial begin #2000000; $fatal(1,"global terminal test timeout"); end
endmodule
