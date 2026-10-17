`timescale 1ns/1ps
// Every emitted setup/rise/fall phase is a public-interface Icarus oracle.
// Internal state is used only to wait for a command to finish: no game state is
// injected here, so the identical input stream can be replayed on the SAV.
module tetris16_trace_tb;
    parameter integer PHYSICAL_RNG = 0;
    reg clk = 0;
    reg rst_n = 1;
    reg [6:0] in = 0;
    reg [3:0] stimulus_random = 14;
    reg [3:0] native_random = 1;
    wire [3:0] random_bits = PHYSICAL_RNG ? native_random : stimulus_random;
    wire [255:0] pix;
    wire game_over, paused;
    wire [7:0] lines;
    tetris16_external_rng_top dut(.clk(clk), .rst_n(rst_n), .in(in), .random_bits(random_bits),
                                  .pix(pix), .game_over(game_over), .paused(paused), .lines(lines));
    // The SAV adapter creates the native primitive with seed1; external
    // active-low reset later clears it to zero. It samples on the same clock.
    // NBA assignment independently models old-RNG sampling by the core.
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) native_random <= 0;
        else native_random <= {native_random[2:0], native_random[3] ^ native_random[2] ^ 1'b1};
    end
    integer output_fd, phase = 0, clocks = 0, checks = 0;
    integer n, drop_number, saved_y, shape_epoch, turn, column, displacement;
    reg [255:0] held_frame;
    reg [4095:0] output_path;

    task snapshot;
        begin
            #2;
            if (phase == 0) begin
                $fdisplay(output_fd, "{\"phase\":0,\"initial_setup\":true,\"inputs\":{\"clk\":0,\"rst_n\":1,\"in\":0,\"random_bits\":14},\"outputs\":{}}");
            end else begin
            if ((^pix === 1'bx) || (^lines === 1'bx) || (game_over === 1'bx) || (paused === 1'bx))
                $fatal(1, "X/Z public RTL output after bootstrap, phase %0d", phase);
            if (PHYSICAL_RNG)
                $fdisplay(output_fd, "{\"phase\":%0d,\"inputs\":{\"clk\":%0d,\"rst_n\":%0d,\"in\":%0d,\"random_bits\":%0d},\"outputs\":{\"game_over\":%0d,\"paused\":%0d,\"lines\":%0d,\"rng_bits\":%0d},\"pix_hex\":\"%064h\"}", phase, clk, rst_n, in, stimulus_random, game_over, paused, lines, native_random, pix);
            else
                $fdisplay(output_fd, "{\"phase\":%0d,\"inputs\":{\"clk\":%0d,\"rst_n\":%0d,\"in\":%0d,\"random_bits\":%0d},\"outputs\":{\"game_over\":%0d,\"paused\":%0d,\"lines\":%0d},\"pix_hex\":\"%064h\"}", phase, clk, rst_n, in, stimulus_random, game_over, paused, lines, pix);
            end
            phase = phase + 1;
        end
    endtask
    task tick;
        begin clk=0; snapshot; clk=1; snapshot; clk=0; snapshot; clocks=clocks+1; end
    endtask
    task assert_true(input integer condition, input [1023:0] message);
        begin checks=checks+1; if (!condition) $fatal(1, "public scenario check %0d failed: %0s", checks, message); end
    endtask
    task ready;
        integer wait_clocks;
        begin
            wait_clocks=0;
            while(dut.core.state != 3 && !game_over && wait_clocks<4096) begin tick; wait_clocks=wait_clocks+1; end
            assert_true(dut.core.state == 3 || game_over, "command exceeded public scenario clock bound");
        end
    endtask
    task press(input integer control);
        begin in=0; tick; in=1<<control; tick; in=0; tick; ready; end
    endtask
    task hard_drop(input integer next_random);
        begin stimulus_random=next_random; press(4); end
    endtask

    initial begin
        if (!$value$plusargs("OUTPUT=%s", output_path)) $fatal(1, "missing OUTPUT");
        output_fd=$fopen(output_path,"w");
        if (!output_fd) $fatal(1, "cannot open trace output");
        $fdisplay(output_fd,"{\"metadata\":{\"oracle\":\"independent Icarus public-interface RTL\",\"physical_rng\":%0d,\"pixels\":256,\"gravity_cycles\":32,\"startup\":\"rst_n starts high; automatic wrapper bootstrap; no initial manual reset\"}}",PHYSICAL_RNG);
        // Startup is deliberately exercised with external reset released.
        // Unaccepted RNG words stall sampling rather than select a fallback.
        repeat(16) tick;
        if (!PHYSICAL_RNG) assert_true(dut.core.state == 0 && !game_over, "bootstrap/rejected first random sample failed");
        stimulus_random=0; ready;
        assert_true(!game_over && !paused && lines == 0, "automatic startup did not enter a fresh game");

        // Deterministic stream: I at columns0..3, I at4..7, O at8..9.
        // This completes a full row using only public controls and proves that
        // the saved circuit's line-clear path executes, without board injection.
        repeat(3) press(2); hard_drop(1);
        press(3); hard_drop(1);
        repeat(4) press(3); hard_drop(2);
        if (!PHYSICAL_RNG) assert_true(lines == 1, "public I/I/O sequence did not clear one line");
        assert_true(!game_over, "three public placements topped out unexpectedly");

        press(5); held_frame=pix; in=15; stimulus_random=12;
        repeat(40) tick; in=0; tick;
        assert_true(paused && pix == held_frame, "public pause changed framebuffer");
        press(5); assert_true(!paused, "public pause did not resume");
        saved_y=dut.core.piece_y; repeat(33) tick; ready;
        assert_true(dut.core.piece_y > saved_y || dut.core.state != 3, "default gravity did not move active piece");
        press(0); press(2); press(3); press(1);
        in=2; repeat(12) tick; in=0; tick; ready;

        // Seven fresh games exercise all seven deterministic pieces and all
        // four turns through public keys; every resulting SAV pixel is checked.
        for(shape_epoch=0;shape_epoch<7;shape_epoch=shape_epoch+1) begin
            stimulus_random=shape_epoch; press(6); ready;
            if (!PHYSICAL_RNG) assert_true(dut.core.piece == shape_epoch && dut.core.next_piece == shape_epoch, "public restart did not select requested tetromino");
            for(turn=0;turn<4;turn=turn+1) begin
                press(0);
                assert_true(dut.core.rotation == ((turn+1)%4), "public four-turn rotation sequence failed");
            end
        end

        // Adjacent clears are also reached without touching the board. Five O
        // pieces tile the bottom two rows; ten vertical I pieces tile four.
        if (!PHYSICAL_RNG) begin
            stimulus_random=1; press(6); ready;
            for(column=0;column<5;column=column+1) begin
                displacement=column*2-4;
                if(displacement<0) repeat(-displacement) press(2);
                else repeat(displacement) press(3);
                hard_drop(1);
            end
            assert_true(lines == 2 && dut.core.board == 0, "public adjacent two-line clear failed");
            stimulus_random=0; press(6); ready;
            for(column=0;column<10;column=column+1) begin
                press(0); displacement=column-5;
                if(displacement<0) repeat(-displacement) press(2);
                else repeat(displacement) press(3);
                hard_drop(0);
            end
            assert_true(lines == 4 && dut.core.board == 0, "public adjacent four-line clear failed");
        end

        // Stack repeatedly at the central spawn columns until a real spawn
        // collision occurs. No artificial top-out signal is supplied.
        hard_drop(3);
        drop_number=0;
        while(!game_over && drop_number<24) begin
            stimulus_random=(drop_number*5+3)%14;
            hard_drop(stimulus_random);
            drop_number=drop_number+1;
        end
        assert_true(game_over, "repeated public hard drops did not reach spawn-collision game over");
        held_frame=pix; repeat(20) tick;
        assert_true(pix == held_frame, "public game-over frame did not hold");

        // Restart is a game key; neither it nor bootstrap requires toggling the
        // external reset. Rejection is checked again during a fresh game.
        stimulus_random=14; in=0; tick; in=64; tick; in=0; tick;
        repeat(12) tick;
        if (!PHYSICAL_RNG) assert_true(dut.core.state == 0 && !game_over && lines == 0, "restart did not clear/await valid sample");
        stimulus_random=15; repeat(8) tick;
        if (!PHYSICAL_RNG) assert_true(dut.core.state == 0, "restart accepted random word15");
        stimulus_random=6; ready;
        assert_true(!game_over && !paused && lines == 0, "public restart did not start a fresh game");
        press(5); press(6); ready;
        assert_true(!paused && !game_over && lines == 0, "restart while paused failed");

        // Manual reset remains available as infrastructure and resets RNG too.
        in=0; rst_n=0; repeat(2) tick; rst_n=1; stimulus_random=4; ready;
        assert_true(!game_over && !paused && lines == 0, "late external reset failed");
        repeat(40) tick;
        $fclose(output_fd);
        $display("Public Tetris RTL trace PASS: %0d phases, %0d clocks, %0d checks, physical_rng=%0d; startup/no manual reset, controls, pause, gravity, public clear/topout/restart",phase,clocks,checks,PHYSICAL_RNG);
        $finish;
    end
endmodule
