`timescale 1ns/1ps
// Emit settled low/high phases for replay of the actual exported circuit.
// The wrapper independently checks learned replies and every screen snapshot.
module chat_pixel_top_tb;
    reg clk=0, rst_n=0;
    reg [27:0] keys=0;
    reg scroll_up=0, scroll_down=0;
    wire [4095:0] pixel;
    wire ready,busy,input_overflow,tx_valid,tx_reply;
    wire [7:0] tx_char;
    chat_top dut(.clk(clk),.rst_n(rst_n),
        .k_q(keys[0]),.k_w(keys[1]),.k_e(keys[2]),.k_r(keys[3]),.k_t(keys[4]),
        .k_y(keys[5]),.k_u(keys[6]),.k_i(keys[7]),.k_o(keys[8]),.k_p(keys[9]),
        .k_a(keys[10]),.k_s(keys[11]),.k_d(keys[12]),.k_f(keys[13]),.k_g(keys[14]),
        .k_h(keys[15]),.k_j(keys[16]),.k_k(keys[17]),.k_l(keys[18]),.k_enter(keys[19]),
        .k_z(keys[20]),.k_x(keys[21]),.k_c(keys[22]),.k_v(keys[23]),.k_b(keys[24]),
        .k_n(keys[25]),.k_m(keys[26]),.k_space(keys[27]),
        .scroll_up(scroll_up),.scroll_down(scroll_down),.pixel(pixel),
        .ready(ready),.busy(busy),.input_overflow(input_overflow),
        .tx_valid(tx_valid),.tx_char(tx_char),.tx_reply(tx_reply));

    integer oracle,cycles=0,records=0,tx_bytes=0,reply_bytes=0,snapshots=0;
    reg [7:0] reply_stream[0:1023];
    reg [27:0] previous_keys=0;
    reg previous_reset=0,previous_up=0,previous_down=0;
    string oracle_path;

    function [63:0] key_name;
        input integer number;
        begin
            case(number)
                0:key_name="k_q";1:key_name="k_w";2:key_name="k_e";
                3:key_name="k_r";4:key_name="k_t";5:key_name="k_y";
                6:key_name="k_u";7:key_name="k_i";8:key_name="k_o";
                9:key_name="k_p";10:key_name="k_a";11:key_name="k_s";
                12:key_name="k_d";13:key_name="k_f";14:key_name="k_g";
                15:key_name="k_h";16:key_name="k_j";17:key_name="k_k";
                18:key_name="k_l";19:key_name="k_enter";20:key_name="k_z";
                21:key_name="k_x";22:key_name="k_c";23:key_name="k_v";
                24:key_name="k_b";25:key_name="k_n";26:key_name="k_m";
                default:key_name="k_space";
            endcase
        end
    endfunction
    function integer key_number;
        input [7:0] character;
        begin
            case(character)
                "q":key_number=0;"w":key_number=1;"e":key_number=2;
                "r":key_number=3;"t":key_number=4;"y":key_number=5;
                "u":key_number=6;"i":key_number=7;"o":key_number=8;
                "p":key_number=9;"a":key_number=10;"s":key_number=11;
                "d":key_number=12;"f":key_number=13;"g":key_number=14;
                "h":key_number=15;"j":key_number=16;"k":key_number=17;
                "l":key_number=18;10:key_number=19;"z":key_number=20;
                "x":key_number=21;"c":key_number=22;"v":key_number=23;
                "b":key_number=24;"n":key_number=25;"m":key_number=26;
                " ":key_number=27;default:key_number=-1;
            endcase
        end
    endfunction

    task write_outputs;
        begin
            if ((^{ready,busy,input_overflow,tx_valid,tx_char,tx_reply}) === 1'bx)
                $fatal(1,"undefined public chat control after reset: ready=%b busy=%b overflow=%b valid=%b char=%b reply=%b top_state=%b terminal_state=%b lm_state=%b",
                    ready,busy,input_overflow,tx_valid,tx_char,tx_reply,dut.state,dut.terminal.state,dut.language_model.state);
            $fwrite(oracle,"\"ready\":%0d,\"busy\":%0d,\"input_overflow\":%0d,\"tx_valid\":%0d,\"tx_char\":%0d,\"tx_reply\":%0d",
                ready,busy,input_overflow,tx_valid,tx_char,tx_reply);
        end
    endtask
    task emit_phase;
        integer key;
        begin
            $fwrite(oracle,"{\"inputs\":{\"clk\":%0d",clk);
            if(records==0 || rst_n!==previous_reset) $fwrite(oracle,",\"rst_n\":%0d",rst_n);
            if(records==0 || scroll_up!==previous_up) $fwrite(oracle,",\"scroll_up\":%0d",scroll_up);
            if(records==0 || scroll_down!==previous_down) $fwrite(oracle,",\"scroll_down\":%0d",scroll_down);
            for(key=0;key<28;key=key+1)
                if(records==0 || keys[key]!==previous_keys[key])
                    $fwrite(oracle,",\"%0s\":%0d",key_name(key),keys[key]);
            $fwrite(oracle,"},\"outputs\":{");
            if(records!=0) write_outputs;
            $fwrite(oracle,"}}\n");
            previous_keys=keys;previous_reset=rst_n;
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
            if(rst_n && input_overflow) $fatal(1,"keyboard overflow in normal dialogue");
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
            if ((^pixel) === 1'bx) $fatal(1,"undefined initialized screen pixel");
            $fwrite(oracle,"{\"inputs\":{},\"outputs\":{");write_outputs;
            $fwrite(oracle,"},\"pixel_hex\":\"%01024h\",\"stage\":\"%0s\",\"terminal_bytes\":%0d,\"scroll_delta\":%0d}\n",
                pixel,stage,tx_bytes,scroll_delta);
            snapshots=snapshots+1;
        end
    endtask
    task key_press;
        input [7:0] character;
        integer number;
        begin
            number=key_number(character);
            if(number<0) $fatal(1,"unsupported test key");
            while(ready!==1'b1) tick;
            keys[number]=1; tick;
            keys[number]=0; tick;
        end
    endtask
    task do_turn;
        input string prompt;
        input string expected_reply;
        input string stage;
        integer character,reply_start,goal;
        begin
            wait_idle;
            reply_start=reply_bytes;
            goal=tx_bytes+prompt.len()+expected_reply.len()+6;
            for(character=0;character<prompt.len();character=character+1)
                key_press(prompt[character]);
            key_press(10);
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
        `include "chat_top_vectors.vh"
        scroll_once(1,1,"scroll_up_1");
        scroll_once(1,1,"scroll_up_2");
        scroll_once(-1,7,"held_scroll_down_once");
        scroll_once(-1,1,"scroll_down_tail");
        $fclose(oracle);
        $display("CHAT_TOP_PASS cycles=%0d halfcycle_records=%0d accepted_terminal_bytes=%0d learned_reply_bytes=%0d pixel_snapshots=%0d",
            cycles,records,tx_bytes,reply_bytes,snapshots);
        $finish;
    end
endmodule
