`timescale 1ns/1ps
module tiny_input_tb;
  reg clk=0,rst_n=0,char_commit=0,ready=0,accept_enable=1;
  reg [7:0] char_in=0;
  wire [4:0] token;
  wire valid,can_accept,overflow,invalid;
  tiny_byte_input dut(.*);
  integer byte_value,wanted,checks=0;
  task tick; begin clk=0;#2;clk=1;#2;end endtask
  task reset; begin rst_n=0;char_commit=0;ready=0;accept_enable=1;tick;rst_n=1;tick;
    if(valid||overflow||invalid) $fatal(1,"input reset");end endtask
  initial begin
    for(byte_value=0;byte_value<256;byte_value=byte_value+1)begin
      reset;char_in=byte_value;char_commit=1;tick;
      wanted=-1;
      if(byte_value>=97&&byte_value<=122)wanted=byte_value-97;
      if(byte_value>=65&&byte_value<=90)wanted=byte_value-65;
      if(byte_value==32)wanted=26;
      if(byte_value==10||byte_value==13)wanted=27;
      if(wanted<0)begin if(valid||!invalid||overflow)$fatal(1,"invalid ASCII %0d",byte_value);end
      else begin
        if(!valid||invalid||overflow||token!==wanted)$fatal(1,"ASCII decode %0d",byte_value);
        char_in=255;repeat(5)tick;
        if(!valid||token!==wanted||invalid||overflow)$fatal(1,"held commit repeated");
        char_commit=0;tick;char_in="z";char_commit=1;ready=1;tick;
        if(valid||!overflow||invalid)$fatal(1,"single pending full pop/push must overflow");
      end
      checks=checks+1;
    end
    reset;accept_enable=0;char_in="a";char_commit=1;tick;
    if(!overflow||valid||invalid)$fatal(1,"disabled input overflow");
    char_commit=0;tick;char_in=0;char_commit=1;tick;
    if(!invalid||!overflow||valid)$fatal(1,"unsupported busy input flag");
    reset;ready=1;
    repeat(40)begin char_in="b";char_commit=1;tick;
      if(!valid||token!=1)$fatal(1,"repeat key lost");
      char_commit=0;tick;if(valid)$fatal(1,"pop failed");end
    $display("TINY_INPUT_PASS exhaustive_ascii=%0d repeated_tokens=40",checks);$finish;
  end
endmodule
