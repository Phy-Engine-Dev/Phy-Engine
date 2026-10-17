`timescale 1ns/1ps
module tetris16_behavior_tb;
    reg clk = 0, rst_n = 1;
    reg [6:0] in = 0;
    reg [3:0] random_bits = 0;
    wire [255:0] pix;
    wire game_over, paused;
    wire [7:0] lines;
    tetris16_core #(.GRAVITY_CYCLES(1000000), .SOFT_DROP_CYCLES(4)) dut
        (.clk(clk), .rst_n(rst_n), .in(in), .random_bits(random_bits),
         .pix(pix), .game_over(game_over), .paused(paused), .lines(lines));
    wire [255:0] gravity_pix;
    wire gravity_over, gravity_paused;
    wire [7:0] gravity_lines;
    tetris16_core #(.GRAVITY_CYCLES(8)) gravity_dut
        (.clk(clk), .rst_n(rst_n), .in(7'd0), .random_bits(4'd1),
         .pix(gravity_pix), .game_over(gravity_over), .paused(gravity_paused), .lines(gravity_lines));

    integer checks = 0;
    integer bx [0:3], by [0:3], ex [0:3], ey [0:3];
    integer shape, turn, k, j, t, temp, min_x, max_x, saved_x, saved_y, chosen;
    reg [159:0] expected_board, saved_board;
    reg [255:0] expected_pix, saved_pix;
    reg [15:0] saved_preview;

    task tick;
        begin
            clk = 0; #1; clk = 1; #1; clk = 0; #1;
            if ((^pix === 1'bx) || (^lines === 1'bx) || (game_over === 1'bx) || (paused === 1'bx))
                $fatal(1, "X/Z public output after reset");
        end
    endtask
    task assert_true(input integer condition, input [1023:0] message);
        begin
            checks = checks + 1;
            if (!condition) $fatal(1, "check %0d failed: %0s", checks, message);
        end
    endtask
    task wait_play;
        integer n;
        begin
            n = 0;
            while ((dut.state != 3) && !game_over && n < 4096) begin tick; n = n + 1; end
            assert_true(dut.state == 3 && !game_over, "spawn/lock exceeded 4096-clock bound");
        end
    endtask
    task wait_finish;
        integer n;
        begin
            n = 0;
            while ((dut.state != 3) && !game_over && n < 4096) begin tick; n = n + 1; end
            assert_true(dut.state == 3 || game_over, "command exceeded 4096-clock bound");
        end
    endtask
    task reset_piece(input integer kind);
        begin
            in = 0; random_bits = kind; rst_n = 0; tick; tick;
            rst_n = 1; wait_play;
            assert_true(dut.piece == kind && dut.next_piece == kind, "random sample did not choose requested piece");
            assert_true(dut.board == 0 && lines == 0 && !paused, "reset did not clear state");
        end
    endtask
    task press(input integer control);
        begin in = 0; tick; in = 1 << control; tick; in = 0; tick;
            if (control < 5 && dut.state != 3 && !game_over && !paused) wait_finish;
        end
    endtask

    // Independent geometry: define each unrotated polyomino, then apply the
    // mathematical clockwise transform about its standard rotation center.
    // No production cell lookup or collision helper is called by this oracle.
    task geometry(input integer kind, input integer rotation);
        integer n, r, old_x, extent;
        begin
            case (kind)
                0: begin bx[0]=0;by[0]=1; bx[1]=1;by[1]=1; bx[2]=2;by[2]=1; bx[3]=3;by[3]=1; end
                1: begin bx[0]=1;by[0]=0; bx[1]=2;by[1]=0; bx[2]=1;by[2]=1; bx[3]=2;by[3]=1; end
                2: begin bx[0]=1;by[0]=0; bx[1]=0;by[1]=1; bx[2]=1;by[2]=1; bx[3]=2;by[3]=1; end
                3: begin bx[0]=1;by[0]=0; bx[1]=2;by[1]=0; bx[2]=0;by[2]=1; bx[3]=1;by[3]=1; end
                4: begin bx[0]=0;by[0]=0; bx[1]=1;by[1]=0; bx[2]=1;by[2]=1; bx[3]=2;by[3]=1; end
                5: begin bx[0]=0;by[0]=0; bx[1]=0;by[1]=1; bx[2]=1;by[2]=1; bx[3]=2;by[3]=1; end
                6: begin bx[0]=2;by[0]=0; bx[1]=0;by[1]=1; bx[2]=1;by[2]=1; bx[3]=2;by[3]=1; end
            endcase
            extent = kind == 0 ? 3 : 2;
            for (n=0; n<4; n=n+1) begin
                ex[n]=bx[n]; ey[n]=by[n];
                if (kind != 1) for (r=0; r<rotation; r=r+1) begin
                    old_x=ex[n]; ex[n]=extent-ey[n]; ey[n]=old_x;
                end
            end
        end
    endtask
    function integer board_count(input [159:0] value);
        integer n;
        begin board_count=0; for(n=0;n<160;n=n+1) board_count=board_count+value[n]; end
    endfunction
    function [15:0] preview(input [255:0] frame);
        integer x,y;
        begin
            preview=0;
            for(y=0;y<4;y=y+1) for(x=0;x<4;x=x+1) preview[y*4+x]=frame[(y+1)*16+x+12];
        end
    endfunction
    task expect_geometry(input integer kind, input integer rotation);
        integer x,y,n,count,origin_x,origin_y;
        reg [159:0] actual, expected;
        reg [15:0] next_expected;
        begin
            geometry(kind, rotation); actual=0; expected=0; count=0; origin_x=$signed(dut.piece_x); origin_y=dut.piece_y;
            for(y=0;y<16;y=y+1) for(x=0;x<10;x=x+1) actual[y*10+x]=pix[y*16+x];
            for(n=0;n<4;n=n+1) expected[(origin_y+ey[n])*10+origin_x+ex[n]]=1;
            if (actual != expected) $display("geometry mismatch shape=%0d turn=%0d x=%0d y=%0d actual=%040h expected=%040h", kind,rotation,dut.piece_x,dut.piece_y,actual,expected);
            assert_true(actual == expected, "visible active cells do not match independent rotated geometry");
            assert_true(board_count(actual) == 4, "tetromino must contain exactly four visible cells");
            geometry(dut.next_piece,0); next_expected=0;
            for(n=0;n<4;n=n+1) next_expected[ey[n]*4+ex[n]]=1;
            assert_true(preview(pix) == next_expected, "next preview geometry/row-major wiring mismatch");
            for(y=0;y<16;y=y+1) assert_true(pix[y*16+10] && !pix[y*16+11], "divider or sidebar spacing mismatch");
        end
    endtask

    initial begin
        // All seven pieces, all four turns, four cells, exact public field and preview.
        for(shape=0;shape<7;shape=shape+1) begin
            reset_piece(shape);
            for(turn=0;turn<4;turn=turn+1) begin
                expect_geometry(shape,turn);
                press(0);
                assert_true(dut.rotation == ((turn+1)%4), "clockwise rotation sequence mismatch");
            end
            assert_true(dut.rotation == 0, "four rotations must return to the initial orientation");
        end

        // Translation stops exactly at both walls for every shape and orientation.
        for(shape=0;shape<7;shape=shape+1) for(turn=0;turn<4;turn=turn+1) begin
            reset_piece(shape);
            for(k=0;k<turn;k=k+1) press(0);
            geometry(shape,turn); min_x=ex[0]; max_x=ex[0];
            for(k=1;k<4;k=k+1) begin
                if(ex[k]<min_x) min_x=ex[k]; if(ex[k]>max_x) max_x=ex[k];
            end
            for(k=0;k<16;k=k+1) press(2);
            assert_true(dut.piece_x == -min_x, "left wall collision failed");
            expect_geometry(shape,turn);
            for(k=0;k<20;k=k+1) press(3);
            assert_true(dut.piece_x == 9-max_x, "right wall collision failed");
            expect_geometry(shape,turn);
        end

        // A stack blocks horizontal movement and an occupied target cell blocks rotation.
        reset_piece(1); dut.board[0*10+3]=1; #1; saved_x=dut.piece_x; press(2);
        assert_true(dut.piece_x == saved_x, "horizontal movement crossed locked stack");
        reset_piece(2); dut.board[2*10+4]=1; #1; press(0);
        assert_true(dut.rotation == 0, "rotation overlapped locked stack");
        reset_piece(0); press(0); for(k=0;k<16;k=k+1) press(2); saved_x=dut.piece_x; press(0);
        assert_true(dut.rotation == 1 && dut.piece_x == saved_x, "rotation at wall must reject colliding orientation");

        // Down is immediate; holding it repeats at four clocks and locks on contact.
        reset_piece(1); saved_y=dut.piece_y; press(1);
        assert_true(dut.piece_y == saved_y+1, "down did not immediately soft drop");
        in=2; repeat(36) tick; in=0; tick;
        if (dut.state != 3) wait_finish;
        assert_true(dut.piece_y >= saved_y+4, "held down did not repeat soft drop");
        reset_piece(1); dut.piece_y=14; #1; press(1); wait_play;
        expected_board=0; expected_board[144]=1; expected_board[145]=1; expected_board[154]=1; expected_board[155]=1;
        assert_true(dut.board == expected_board, "soft drop did not lock four bottom cells");

        // Preview is stable while RNG changes, and promotes exactly on the next spawn.
        reset_piece(2); saved_preview=preview(pix); random_bits=6; repeat(9) tick;
        assert_true(preview(pix) == saved_preview && dut.next_piece == 2, "next piece changed before lock");
        press(4); wait_play;
        assert_true(dut.piece == 2 && dut.next_piece == 6 && board_count(dut.board) == 4, "hard drop/next promotion mismatch");
        assert_true(dut.rotation == 0 && dut.piece_x == 3 && dut.piece_y == 0, "next spawn position/orientation mismatch");

        // Hard drop must land above a stack, rather than pass through it.
        reset_piece(1); dut.board[154]=1; dut.board[155]=1; #1; press(4); wait_play;
        expected_board=0; expected_board[134]=1; expected_board[135]=1; expected_board[144]=1; expected_board[145]=1;
        expected_board[154]=1; expected_board[155]=1;
        assert_true(dut.board == expected_board, "hard drop crossed stack or locked at wrong height");

        // Pause freezes active movement, gravity, RNG sampling and busy hard-drop state.
        reset_piece(5); press(5); saved_pix=pix; saved_board=dut.board; saved_x=dut.piece_x; saved_y=dut.piece_y;
        random_bits=4; in=31; repeat(40) tick; in=0; tick;
        assert_true(paused && pix == saved_pix && dut.board == saved_board && dut.piece_x == saved_x && dut.piece_y == saved_y,
                    "pause did not freeze active game");
        assert_true(pix[6*16+12] && !pix[6*16+14], "pause status pixel mismatch");
        press(5); assert_true(!paused, "pause did not resume");
        in=16; tick; in=0; tick; press(5); saved_y=dut.piece_y; saved_board=dut.board;
        repeat(30) tick; assert_true(paused && dut.piece_y == saved_y && dut.board == saved_board, "pause did not freeze serial hard drop");
        press(5); wait_play;

        // Two adjacent clears are rescanned. A marker above them must fall exactly twice.
        reset_piece(1); dut.board=0;
        dut.board[149:140]=10'b1111001111; dut.board[159:150]=10'b1111001111; dut.board[130]=1;
        #1; press(4); wait_play; expected_board=0; expected_board[150]=1;
        assert_true(lines == 2 && dut.board == expected_board, "adjacent two-line clear/row shift failed");
        assert_true(pix[8*16+13] && !pix[8*16+12], "line-counter low sidebar wiring mismatch");

        // A vertical I completes four adjacent rows; marker falls four rows.
        reset_piece(0); press(0); dut.board=0;
        for(k=12;k<16;k=k+1) dut.board[k*10 +: 10]=10'b1111011111;
        dut.board[110]=1; #1; press(4); wait_play; expected_board=0; expected_board[150]=1;
        assert_true(lines == 4 && dut.board == expected_board, "four-line clear/row shift failed");

        // Blocked next spawn sets game over. Restart clears board, pause and score.
        reset_piece(1); dut.board[4]=1; dut.piece_y=14; #1; press(4);
        k=0; while(!game_over && k<4096) begin tick; k=k+1; end
        assert_true(game_over && dut.state == 9 && pix[6*16+14], "spawn collision did not top out");
        saved_board=dut.board; repeat(20) tick; assert_true(dut.board == saved_board, "game over did not hold locked board");
        press(6); wait_play; assert_true(!game_over && !paused && lines == 0 && dut.board == 0, "start/restart did not clear game over");
        press(5); press(6); wait_play; assert_true(!paused && dut.board == 0, "restart while paused did not start fresh game");

        // Reject 14/15 without sampling a biased fallback. Accepted words cover all seven IDs twice.
        in=0; rst_n=0; random_bits=14; tick; rst_n=1; repeat(10) tick;
        assert_true(dut.state == 0 && !game_over && dut.board == 0, "invalid random word14 was accepted");
        random_bits=15; repeat(10) tick; assert_true(dut.state == 0, "invalid random word15 was accepted");
        random_bits=6; tick; random_bits=15; repeat(10) tick;
        assert_true(dut.state == 1 && dut.piece == 6, "next selection failed to reject invalid random word");
        random_bits=3; wait_play; assert_true(dut.next_piece == 3, "next selection failed after rejection");
        for(k=0;k<14;k=k+1) begin
            in=0; rst_n=0; random_bits=k; tick; rst_n=1; wait_play;
            assert_true(dut.piece == k%7 && dut.next_piece == k%7, "accepted random words did not cover all seven IDs evenly");
        end

        // Independent small fixture proves gravity cadence without user input.
        in=0; rst_n=0; tick; rst_n=1;
        while(gravity_dut.state != 3) tick;
        saved_y=gravity_dut.piece_y;
        repeat(7) tick; assert_true(gravity_dut.piece_y == saved_y, "gravity fell early");
        tick; k=0; while(gravity_dut.state != 3 && k<16) begin tick; k=k+1; end
        assert_true(gravity_dut.piece_y == saved_y+1, "gravity did not fall after configured cadence and collision transaction");
        $display("Tetris directed behavior PASS: %0d independent checks; seven shapes/four turns, walls/stack, soft/hard drop, next, pause/restart, 2/4-line clears, topout, RNG rejection, gravity", checks);
        $finish;
    end
endmodule
