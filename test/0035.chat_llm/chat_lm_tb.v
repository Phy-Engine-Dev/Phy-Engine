`timescale 1ns/1ps
module chat_lm_tb;
    reg clk=0, rst_n=0, clear=0, input_valid=0, start_generate=0, output_ready=0;
    reg [4:0] input_token=0;
    wire input_ready, output_valid, busy;
    wire [4:0] output_token;
    integer cycles=0, checked=0, waits;
    chat_lm dut(.clk(clk), .rst_n(rst_n), .clear(clear), .input_valid(input_valid),
                .input_token(input_token), .input_ready(input_ready), .start_generate(start_generate),
                .output_valid(output_valid), .output_token(output_token), .output_ready(output_ready), .busy(busy));
    always #5 clk=~clk;
    always @(posedge clk) begin
        cycles=cycles+1;
        if (cycles > 2000000) $fatal(1,"model timeout");
    end
    task clear_model;
        begin
            @(negedge clk); clear=1;
            @(negedge clk); clear=0;
            while (!input_ready) @(negedge clk);
            if (output_valid || busy) $fatal(1,"clear/BOS handshake");
        end
    endtask
    task feed(input [4:0] value);
        begin
            while (!input_ready) @(negedge clk);
            input_token=value; input_valid=1;
            @(negedge clk); input_valid=0;
            while (!input_ready) @(negedge clk);
        end
    endtask
    task begin_generation;
        begin
            start_generate=1;
            @(negedge clk); start_generate=0;
        end
    endtask
    task expect_token(input [4:0] expected);
        reg [4:0] held;
        begin
            while (!output_valid) @(negedge clk);
            if (output_token !== expected) $fatal(1,"token mismatch index=%0d expected=%0d got=%0d",checked,expected,output_token);
            held=output_token;
            // Exercise output backpressure and assert both valid and token stay stable.
            for (waits=0; waits<7+(checked%13); waits=waits+1) begin
                @(negedge clk);
                if (!output_valid || output_token !== held || input_ready || !busy)
                    $fatal(1,"unstable output under backpressure");
            end
            output_ready=1;
            @(negedge clk); output_ready=0;
            checked=checked+1;
        end
    endtask
    task finish_generation;
        begin
            if (!input_ready || busy || output_valid) $fatal(1,"EOS must complete generation");
        end
    endtask
    initial begin
        repeat(3) @(negedge clk);
        rst_n=1;
        `include "model/test_vectors.vh"
        $display("PASS chat_lm exact_integer_tokens=%0d cycles=%0d",checked,cycles);
        $finish;
    end
endmodule
