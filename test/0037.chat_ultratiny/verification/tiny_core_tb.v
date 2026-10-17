`timescale 1ns/1ps
module tiny_core_tb;
 reg clk=0,rst_n=0,clear=0,input_valid=0,start_generate=0,output_ready=0;
 reg [4:0] input_token=0;
 wire input_ready,output_valid,busy;
 wire [4:0] output_token;
 tiny_core dut(.*);
 reg signed [2:0] words[0:511];
 reg signed [6:0] contexts[0:7679],decoder_expected[0:7679];
 integer encoder_wanted[0:3],position_index_expected=0;
 integer expected_acc=0,expected_hidden[0:3],expected_context[0:3];
 integer checks=0,romchecks=0,cycles=0,i,j,p,t,a,k,unknown,even,odd,first_cycles=-1,following_cycles=-1;
 integer signed_result,rounded_result,best_value,best_id,score,started,latency,old_token;
 integer accepted_started=-1,accepted_latency=-1;
 reg [7:0] address4;
 reg signed [2:0] forced_coefficient;
 reg signed [6:0] forced_hidden;
 integer coefficient,hidden_value,productchecks=0;
 reg [4:0] held_token;
 reg signed [6:0] held_context[0:3];
 string directory;
 always #5 clk=~clk;
 function integer clip;
   input integer raw;integer r;begin r=(raw+2)>>>2;clip=r>63?63:(r< -64?-64:r);end
 endfunction
 function integer expected_address;
  begin case(dut.state)
    1:expected_address=dut.token*4+dut.neuron;
    2:expected_address=136+dut.neuron;
    3:expected_address=(dut.autoregressive?314:120)+dut.neuron*4+dut.index;
    8:expected_address=290+dut.neuron*6+dut.index;
    6:expected_address=140+dut.logit_token*4+dut.index;
    default:expected_address=0;endcase end
 endfunction
 always @(posedge clk) begin
   cycles=cycles+1;
   if(rst_n&&!clear)begin
    a=expected_address();
    if(dut.address!==a)$fatal(1,"address state=%0d got=%0d expected=%0d",dut.state,dut.address,a);
    if(dut.state==1)begin expected_acc=64*$signed(words[a]);position_index_expected=0;end
    if(dut.state==2)begin
      if($signed(dut.accumulator)!==expected_acc)$fatal(1,"WX prefix");
      expected_acc=expected_acc+64*$signed(words[a]);end
    if(dut.state==8)begin
      if(dut.index!==position_index_expected)$fatal(1,"position schedule requires0..5");
      position_index_expected=position_index_expected+1;
      if($signed(dut.accumulator)!==expected_acc)$fatal(1,"position prefix");
      if(dut.reply_count[dut.index])expected_acc=expected_acc+64*$signed(words[a]);end
    if(dut.state==3||dut.state==6)begin
      if(dut.state==3||dut.index!==0)
        if($signed(dut.accumulator)!==expected_acc)$fatal(1,"pair prefix state=%0d index=%0d got=%0d expected=%0d",dut.state,dut.index,$signed(dut.accumulator),expected_acc);
      even=dut.state==6?expected_hidden[dut.index]:$signed(dut.hidden[dut.index]);
      odd=dut.state==6?expected_hidden[dut.index+1]:$signed(dut.hidden[dut.index+1]);
      if($signed(dut.product_even)!==$signed(words[a])*even||$signed(dut.product_odd)!==$signed(words[a+1])*odd)
        $fatal(1,"both signed products");
      if(dut.state==6&&dut.index==0)expected_acc=64*$signed(words[260+dut.logit_token]);
      if(dut.index!==0&&dut.index!==2)$fatal(1,"pair schedule even0/2");
      expected_acc=expected_acc+$signed(words[a])*even+$signed(words[a+1])*odd;
      if($signed(dut.completed_accumulator)!==expected_acc)$fatal(1,"completed pair incl final term");
      checks=checks+1;
    end
    if(dut.state==4)begin
      if($signed(dut.accumulator)!==expected_acc||$signed(dut.rounded)!==((expected_acc+2)>>>2))$fatal(1,"signed rounding");
      expected_hidden[dut.neuron]=clip(expected_acc);
    end
    if(dut.state==5)begin
      for(j=0;j<4;j=j+1)if($signed(dut.hidden_next[j])!==expected_hidden[j])$fatal(1,"hidden result");
    end
   end
 end
 task idle;
  integer n;begin n=0;while(!input_ready)begin @(negedge clk);n=n+1;if(n>1000)$fatal(1,"idle timeout");end end
 endtask
 task fresh;
  begin @(negedge clk);clear=1;input_valid=0;start_generate=0;output_ready=0;
   @(negedge clk);clear=0;idle;end
 endtask
 task send;
  input integer token_value;
  begin idle;@(negedge clk);
   for(k=0;k<4;k=k+1)begin
     encoder_wanted[k]=64*($signed(words[token_value*4+k])+$signed(words[136+k]));
     for(j=0;j<4;j=j+1)encoder_wanted[k]=encoder_wanted[k]+$signed(dut.hidden[j])*$signed(words[120+k*4+j]);
     encoder_wanted[k]=clip(encoder_wanted[k]);
   end
   input_token=token_value;input_valid=1;started=cycles;
   @(negedge clk);input_valid=0;idle;latency=cycles-started;
   if(latency!==22)$fatal(1,"encoder cycles got=%0d expected22",latency);
   for(k=0;k<4;k=k+1)if($signed(dut.hidden[k])!==encoder_wanted[k])$fatal(1,"independent encoder commit");
  end
 endtask
 task decode_case;
  input integer previous,position,vector;
  begin
   fresh;
   @(negedge clk);for(k=0;k<4;k=k+1)begin dut.hidden[k]=contexts[vector*4+k];expected_context[k]=$signed(contexts[vector*4+k]);end
   start_generate=1;started=cycles;
   @(negedge clk);start_generate=0;dut.token=previous;dut.reply_count=position;
   while(!output_valid)@(negedge clk);
   latency=cycles-started;if(latency!==102)$fatal(1,"first reply cycles got=%0d expected102",latency);
   for(k=0;k<4;k=k+1)if(dut.hidden_next[k]!==decoder_expected[vector*4+k])$fatal(1,"independent decoder prev/position math");
   best_value=-8192;best_id=0;
   for(t=0;t<30;t=t+1)if(t!==27&&t!==29)begin
      score=64*$signed(words[260+t]);
      for(k=0;k<4;k=k+1)score=score+expected_hidden[k]*$signed(words[140+t*4+k]);
      if(score>best_value)begin best_value=score;best_id=t;end
   end
   if(output_token!==(position==63?28:best_id))$fatal(1,"argmax/tie/cap prev=%0d pos=%0d",previous,position);
   held_token=output_token;
   repeat(3)begin @(negedge clk);
     if(!output_valid||output_token!==held_token||input_ready)$fatal(1,"backpressure stability");
     for(k=0;k<4;k=k+1)if($signed(dut.hidden[k])!==expected_context[k])$fatal(1,"decoder changed context");
   end
  end
 endtask
 initial begin
  if(!$value$plusargs("DATA=%s",directory))$fatal(1,"DATA required");
  $readmemh({directory,"/words.mem"},words);$readmemh({directory,"/contexts.mem"},contexts);
  $readmemh({directory,"/decoder.mem"},decoder_expected);
  repeat(3)@(negedge clk);rst_n=1;idle;
  // Coefficient ROM proof: every known and every four-state eight-bit address.
  for(p=0;p<65536;p=p+1)begin
    unknown=0;for(k=0;k<8;k=k+1)case((p>>(2*k))&3)
      0:address4[k]=0;1:address4[k]=1;2:begin address4[k]=1'bx;unknown=1;end
      3:begin address4[k]=1'bz;unknown=1;end endcase
    force dut.weights.pair_address=address4;#1;
    if(unknown)begin if(dut.weight_even!==0||dut.weight_odd!==0)$fatal(1,"ROM unknown default");end
    else if(dut.weight_even!==words[address4*2]||dut.weight_odd!==words[address4*2+1])$fatal(1,"ROM known words");
    romchecks=romchecks+1;
  end
  release dut.weights.pair_address;
  // Complete valid BO lookup plus padded controls.
  for(p=0;p<32;p=p+1)begin dut.logit_token=p;#1;
   if($signed(dut.output_bias_weight)!==(p<30?$signed(words[260+p]):0))$fatal(1,"BO lookup %0d",p);end
  // Exhaust the actual Verilog signed multiplier and both-product carry chain.
  fresh;
  for(coefficient=-4;coefficient<=3;coefficient=coefficient+1)
    for(hidden_value=-64;hidden_value<=63;hidden_value=hidden_value+1)begin
      forced_coefficient=coefficient;forced_hidden=hidden_value;
      force dut.weight_even=forced_coefficient;force dut.weight_odd=forced_coefficient;
      force dut.even_hidden=forced_hidden;force dut.odd_hidden=forced_hidden;#1;
      if($signed(dut.product_even)!==coefficient*hidden_value||$signed(dut.product_odd)!==coefficient*hidden_value)
        $fatal(1,"exhaustive signed RTL product");
      if($signed(dut.completed_accumulator)!==$signed(dut.accumulator)+2*coefficient*hidden_value)
        $fatal(1,"both-products carry incl512");
      productchecks=productchecks+1;
    end
  release dut.weight_even;release dut.weight_odd;release dut.even_hidden;release dut.odd_hidden;
  fresh;for(p=0;p<30;p=p+1)send(p);
  for(p=0;p<64;p=p+1)for(i=0;i<30;i=i+1)decode_case(i,p,p*30+i);
  // Async reset while holding an unaccepted output removes valid immediately.
  #1;rst_n=0;#1;if(output_valid||dut.autoregressive)$fatal(1,"async WAIT_OUT reset");
  @(negedge clk);rst_n=1;idle;
  // Continuous generation: verify accepted-output recurrence and forced EOS at cap.
  fresh;send(27);@(negedge clk);start_generate=1;started=cycles;
  @(negedge clk);start_generate=0;old_token=27;
  for(p=0;p<64;p=p+1)begin
   while(!output_valid)@(negedge clk);
   latency=cycles-started;
   if(p==0)first_cycles=latency;else begin
     following_cycles=latency;accepted_latency=cycles-accepted_started;
     if(accepted_latency!==101)$fatal(1,"accept-to-valid actual elapsed %0d",accepted_latency);
   end
   if(dut.token!==old_token||dut.reply_count!==p)$fatal(1,"previous-token/reply-position recurrence");
   if(latency!==102)$fatal(1,"stream interval %0d",latency);
   best_value=-8192;best_id=0;
   for(t=0;t<30;t=t+1)if(t!==27&&t!==29)begin
    score=64*$signed(words[260+t]);for(k=0;k<4;k=k+1)score=score+expected_hidden[k]*$signed(words[140+t*4+k]);
    if(score>best_value)begin best_value=score;best_id=t;end end
   if(output_token!==(p==63?28:best_id))$fatal(1,"stream token/cap");
   old_token=output_token;output_ready=1;started=cycles;
   @(negedge clk);output_ready=0;accepted_started=cycles;
   if(old_token==28)begin p=64;idle;end
  end
  // Async abort mid encoder and clear during decoder/backpressure.
  fresh;@(negedge clk);input_valid=1;input_token=3;
  @(negedge clk);input_valid=0;repeat(3)@(negedge clk);#1;rst_n=0;#1;
  if(output_valid||dut.state!==1||dut.token!==29)$fatal(1,"async core reset immediate");
  for(k=0;k<4;k=k+1)if(dut.hidden[k]!==0)$fatal(1,"async hidden reset");
  @(negedge clk);rst_n=1;idle;send(27);
  @(negedge clk);start_generate=1;@(negedge clk);start_generate=0;
  repeat(13)@(negedge clk);fresh;
  if(output_valid||dut.autoregressive)$fatal(1,"clear did not abort");
  $display("TINY_CORE_PASS signed_pair_checks=%0d rom_four_state_addresses=%0d exhaustive_signed_products=%0d decoder_cases=1920 encoder_cycles=22 first_cycles=%0d steady_cycles=%0d accept_to_valid_cycles=%0d",checks,romchecks,productchecks,first_cycles,following_cycles,accepted_latency);
  $finish;
 end
 initial begin #6000000;$fatal(1,"core global timeout");end
endmodule
