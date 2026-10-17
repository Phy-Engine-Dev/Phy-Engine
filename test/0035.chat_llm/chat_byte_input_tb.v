`timescale 1ns/1ps
module chat_byte_input_tb;
    reg clk=0,rst_n=0,char_commit=0,ready=0;
    reg [7:0] char_in=0;
    wire [4:0] token;
    wire valid,can_accept,overflow,invalid;
    localparam QUEUE_DEPTH=4;
    chat_byte_input #(.DEPTH(QUEUE_DEPTH)) dut(.clk(clk),.rst_n(rst_n),.char_in(char_in),
        .char_commit(char_commit),.token(token),.valid(valid),.ready(ready),
        .can_accept(can_accept),.overflow(overflow),.invalid(invalid));
    integer i,checks=0,accepted=0,rejected=0;
    reg allowed;
    reg [4:0] expected;
    task cycle;
        begin clk=0; #5; clk=1; #5; clk=0; #5; end
    endtask
    task reset;
        begin
            rst_n=0; char_in=0; char_commit=0; ready=0;
            cycle; cycle; rst_n=1; cycle;
            if(valid !== 0 || token !== 0 || can_accept !== 1 ||
                overflow !== 0 || invalid !== 0) $fatal(1,"byte input reset");
            checks=checks+1;
        end
    endtask
    task submit;
        input [7:0] value;
        begin
            char_in=value; cycle; // Set the value before the commit edge.
            char_commit=1; cycle; char_commit=0; cycle;
        end
    endtask
    task consume;
        input [4:0] value;
        begin
            if(valid !== 1 || token !== value)
                $fatal(1,"byte token got=%0d expected=%0d",token,value);
            ready=1; cycle; ready=0; checks=checks+1;
        end
    endtask
    initial begin
        // Exhaustive byte decoding, including uppercase normalization and both
        // Enter encodings. Unsupported bytes cannot enter the inference FIFO.
        for(i=0;i<256;i=i+1) begin
            reset;
            allowed=1;
            if(i>=97 && i<=122) expected=i-97;
            else if(i>=65 && i<=90) expected=i-65;
            else if(i==32) expected=26;
            else if(i==10 || i==13) expected=27;
            else allowed=0;
            submit(i);
            if(allowed) begin
                if(invalid !== 0) $fatal(1,"valid ASCII rejected: %0d",i);
                consume(expected); accepted=accepted+1;
                if(valid !== 0) $fatal(1,"duplicate ASCII token");
            end else begin
                if(valid !== 0 || invalid !== 1) $fatal(1,"invalid byte accepted: %0d",i);
                rejected=rejected+1;
            end
            checks=checks+1;
        end
        reset;
        char_in=104; cycle; char_commit=1; cycle;
        consume(7);
        char_in=105;
        repeat(8) cycle;
        if(valid !== 0) $fatal(1,"held commit repeated or captured changed byte");
        char_commit=0; cycle; submit(105); consume(8); checks=checks+1;

        // Circular FIFO ordering and a full simultaneous pop/push.
        reset;
        for(i=0;i<QUEUE_DEPTH;i=i+1) submit(97);
        if(can_accept !== 0 || overflow !== 0) $fatal(1,"full byte FIFO status");
        char_in=98; cycle; char_commit=1; ready=1; cycle;
        char_commit=0; ready=0; cycle;
        if(can_accept !== 0 || overflow !== 0) $fatal(1,"full byte FIFO simultaneous transfer");
        for(i=0;i<QUEUE_DEPTH-1;i=i+1) consume(0);
        consume(1); checks=checks+1;

        for(i=0;i<QUEUE_DEPTH;i=i+1) submit(99);
        submit(100);
        if(overflow !== 1) $fatal(1,"missing byte FIFO overflow report");
        for(i=0;i<QUEUE_DEPTH;i=i+1) consume(2);
        if(valid !== 0) $fatal(1,"overflow overwrote or reordered earlier byte");
        reset;
        for(i=0;i<40;i=i+1) begin submit(122); consume(25); end
        $display("CHAT_BYTE_INPUT_PASS checks=%0d accepted_ascii=%0d rejected_bytes=%0d",checks,accepted,rejected);
        $finish;
    end
endmodule
