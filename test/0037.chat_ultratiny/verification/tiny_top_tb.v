`timescale 1ns/1ps
// Emit settled low/high phases for replay of the actual exported circuit.
// The wrapper independently checks learned replies and every screen snapshot.
module tiny_top_tb;
    reg clk=0, rst_n=0;
    reg [7:0] char_in=0;
    reg char_commit=0;
    reg scroll_up=0, scroll_down=0;
    wire [127:0] display_bytes;
    wire ready,busy,input_overflow,input_invalid,tx_valid,tx_reply;
    wire [7:0] tx_char;
    tiny_top dut(.clk(clk),.rst_n(rst_n),.char_in(char_in),.char_commit(char_commit),
        .scroll_up(scroll_up),.scroll_down(scroll_down),.display_bytes(display_bytes),
        .ready(ready),.busy(busy),.input_overflow(input_overflow),.input_invalid(input_invalid),
        .tx_valid(tx_valid),.tx_char(tx_char),.tx_reply(tx_reply));

    integer oracle,cycles=0,records=0,tx_bytes=0,reply_bytes=0,snapshots=0;
    reg [7:0] reply_stream[0:1023];
    reg [7:0] previous_character=0;
    reg previous_commit=0;
    reg previous_reset=0,previous_up=0,previous_down=0;
    string oracle_path;

    task write_outputs;
        begin
            if ((^{ready,busy,input_overflow,input_invalid,tx_valid,tx_char,tx_reply}) === 1'bx)
                $fatal(1,"undefined public chat control after reset: ready=%b busy=%b overflow=%b invalid=%b valid=%b char=%b reply=%b top_state=%b terminal_state=%b lm_state=%b",
                    ready,busy,input_overflow,input_invalid,tx_valid,tx_char,tx_reply,dut.state,dut.terminal.state,dut.language_model.state);
            $fwrite(oracle,"\"ready\":%0d,\"busy\":%0d,\"input_overflow\":%0d,\"input_invalid\":%0d,\"tx_valid\":%0d,\"tx_char\":%0d,\"tx_reply\":%0d",
                ready,busy,input_overflow,input_invalid,tx_valid,tx_char,tx_reply);
        end
    endtask
    task emit_phase;
        begin
            $fwrite(oracle,"{\"inputs\":{\"clk\":%0d",clk);
            if(records==0 || rst_n!==previous_reset) $fwrite(oracle,",\"rst_n\":%0d",rst_n);
            if(records==0 || scroll_up!==previous_up) $fwrite(oracle,",\"scroll_up\":%0d",scroll_up);
            if(records==0 || scroll_down!==previous_down) $fwrite(oracle,",\"scroll_down\":%0d",scroll_down);
            if(records==0 || char_in!==previous_character) $fwrite(oracle,",\"char_in\":%0d",char_in);
            if(records==0 || char_commit!==previous_commit) $fwrite(oracle,",\"char_commit\":%0d",char_commit);
            $fwrite(oracle,"},\"outputs\":{");
            if(records!=0) write_outputs;
            $fwrite(oracle,"}}\n");
            previous_character=char_in;previous_commit=char_commit;previous_reset=rst_n;
            previous_up=scroll_up;previous_down=scroll_down;
            records=records+1;
        end
    endtask
    task tick;
        begin
            clk=0; #1; emit_phase;
            clk=1; #1; emit_phase;
            if(rst_n && tx_valid) begin
                tx_bytes=tx_bytes+1;
                if(tx_reply) begin
                    if(reply_bytes>=1024) $fatal(1,"reply stream capacity");
                    reply_stream[reply_bytes]=tx_char;
                    reply_bytes=reply_bytes+1;
                end
            end
            if(rst_n && (input_overflow || input_invalid)) $fatal(1,"byte input error in normal dialogue");
            cycles=cycles+1;
            if(cycles>300000) $fatal(1,"global chat test timeout");
        end
    endtask
    task wait_idle;
        begin while(busy!==1'b0) tick; end
    endtask
    task snapshot;
        input string stage;
        input integer scroll_delta;
        begin
            if(busy!==1'b0) $fatal(1,"screen snapshot while incomplete");
            if ((^display_bytes) === 1'bx) $fatal(1,"undefined initialized ASCII display byte");
            $fwrite(oracle,"{\"inputs\":{},\"outputs\":{");write_outputs;
            $fwrite(oracle,"},\"display_hex\":\"%0h\",\"stage\":\"%0s\",\"terminal_bytes\":%0d,\"scroll_delta\":%0d}\n",
                display_bytes,stage,tx_bytes,scroll_delta);
            snapshots=snapshots+1;
        end
    endtask
    task byte_commit;
        input [7:0] character;
        input integer hold_cycles;
        integer held;
        begin
            while(ready!==1'b1) tick;
            char_in=character;char_commit=1;
            for(held=0;held<hold_cycles;held=held+1) tick;
            char_commit=0;tick;
        end
    endtask
    task do_turn;
        input string prompt;
        input string expected_reply;
        input string stage;
        input integer enter_byte;
        integer character,reply_start,goal;
        begin
            wait_idle;
            reply_start=reply_bytes;
            goal=tx_bytes+prompt.len()+expected_reply.len()+6;
            for(character=0;character<prompt.len();character=character+1)
                byte_commit(prompt[character],character==0 ? 5 : 1);
            byte_commit(enter_byte,1);
            while(busy!==1'b0 || tx_bytes<goal) tick;
            if(tx_bytes!=goal || reply_bytes-reply_start!=expected_reply.len())
                $fatal(1,"turn byte count mismatch for %0s",prompt);
            for(character=0;character<expected_reply.len();character=character+1)
                if(reply_stream[reply_start+character]!==expected_reply[character])
                    $fatal(1,"learned reply mismatch for %0s at %0d: got=%0d expected=%0d",
                        prompt,character,reply_stream[reply_start+character],expected_reply[character]);
            snapshot(stage,0);
        end
    endtask
    task scroll_once;
        input integer delta;
        input integer hold_cycles;
        input string stage;
        integer held;
        begin
            wait_idle;
            if(delta>0) scroll_up=1;else scroll_down=1;
            for(held=0;held<hold_cycles;held=held+1) tick;
            scroll_up=0;scroll_down=0;tick;
            wait_idle;snapshot(stage,delta);
        end
    endtask

    initial begin
        if(!$value$plusargs("ORACLE=%s",oracle_path)) $fatal(1,"missing +ORACLE path");
        oracle=$fopen(oracle_path,"w");
        if(!oracle) $fatal(1,"cannot write chat oracle");
        repeat(3) tick;
        rst_n=1;tick;wait_idle;
        if(tx_bytes!=2 || reply_bytes!=0) $fatal(1,"initial user prefix");
        snapshot("initial",0);
        `include "tiny_top_vectors.vh"
        scroll_once(1,1,"scroll_up_1");
        scroll_once(1,1,"scroll_up_2");
        scroll_once(-1,7,"held_scroll_down_once");
        scroll_once(-1,1,"scroll_down_tail");
        // Reset the whole public pipeline after history/scroll use.
        rst_n=0;repeat(3)tick;rst_n=1;tick;wait_idle;
        snapshot("reset_initialized_user_prefix",0);
        $fclose(oracle);
        $display("TINY_TOP_PASS cycles=%0d halfcycle_records=%0d accepted_terminal_bytes=%0d learned_reply_bytes=%0d ascii_display_snapshots=%0d",
            cycles,records,tx_bytes,reply_bytes,snapshots);
        $finish;
    end
endmodule
