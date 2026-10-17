`timescale 1ns/1ps
module chat_keyboard_tb;
    reg clk=0,rst_n=0,ready=0;
    reg [27:0] keys=0;
    wire [4:0] token;
    wire valid,can_accept,overflow;
    chat_keyboard dut(.clk(clk),.rst_n(rst_n),.keys(keys),.token(token),
        .valid(valid),.ready(ready),.can_accept(can_accept),.overflow(overflow));
    localparam [223:0] KEY_ASCII="qwertyuiopasdfghjkl\nzxcvbnm ";
    integer i,j,checks=0;
    reg [7:0] expected_char;
    reg [4:0] expected_token;

    task cycle;
        begin clk=0; #5; clk=1; #5; clk=0; #5; end
    endtask
    task reset;
        begin
            rst_n=0; keys=0; ready=0; cycle; cycle; rst_n=1; cycle;
            if(valid !== 0 || token !== 0 || can_accept !== 1 || overflow !== 0)
                $fatal(1,"reset state");
            checks=checks+1;
        end
    endtask
    task press;
        input integer index;
        begin keys=28'd1 << index; cycle; keys=0; cycle; end
    endtask
    task consume;
        input [4:0] expected;
        begin
            if(valid !== 1 || token !== expected)
                $fatal(1,"token order: got %0d expected %0d",token,expected);
            checks=checks+1;
            ready=1; cycle; ready=0;
        end
    endtask

    initial begin
        reset;
        for(i=0;i<28;i=i+1) begin
            expected_char=KEY_ASCII[(27-i)*8 +:8];
            if(expected_char==10) expected_token=27;
            else if(expected_char==32) expected_token=26;
            else expected_token=expected_char-97;
            press(i); consume(expected_token);
            if(valid !== 0) $fatal(1,"extra key token");
            checks=checks+1;
        end

        // A held physical switch has one event until released.
        keys=1; cycle;
        for(j=0;j<5;j=j+1) cycle;
        consume(16);
        for(j=0;j<5;j=j+1) cycle;
        if(valid !== 0) $fatal(1,"held-key autorepeat");
        keys=0; cycle; checks=checks+1;

        // Multiple rising keys have deterministic position priority.
        keys=(28'd1 << 27) | 1; cycle; keys=0; cycle;
        consume(16);
        if(valid !== 0) $fatal(1,"simultaneous-key duplicate");
        checks=checks+1;

        // FIFO bursts and simultaneous full-queue read/write.
        for(i=0;i<16;i=i+1) press(0);
        if(can_accept !== 0 || overflow !== 0) $fatal(1,"full FIFO status");
        checks=checks+1;
        ready=1; keys=28'd1 << 27; cycle;
        ready=0; keys=0; cycle;
        if(can_accept !== 0 || overflow !== 0) $fatal(1,"full simultaneous transfer");
        checks=checks+1;
        for(i=0;i<15;i=i+1) consume(16);
        consume(26);
        if(valid !== 0 || can_accept !== 1) $fatal(1,"FIFO drain");
        checks=checks+1;

        // An overrun is visible, never silently replaces an earlier token.
        for(i=0;i<16;i=i+1) press(0);
        press(1);
        if(overflow !== 1) $fatal(1,"missing overflow report");
        checks=checks+1;
        for(i=0;i<16;i=i+1) consume(16);
        if(valid !== 0) $fatal(1,"overflow reordered queue");
        checks=checks+1;
        reset;
        for(i=0;i<40;i=i+1) begin
            press(20); consume(25);
        end
        $display("CHAT_KEYBOARD_PASS checks=%0d",checks);
        $finish;
    end
endmodule
