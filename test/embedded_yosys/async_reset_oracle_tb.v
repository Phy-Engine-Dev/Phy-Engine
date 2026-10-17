`timescale 1ns/1ps
`include "async_reset_fixture.v"
module async_reset_oracle_tb #(parameter INITIAL_CLK=0);
  reg clk=INITIAL_CLK,arst_n=1,arst_p=0,en=1;
  reg [1:0] data=2;
  wire [1:0] q_pn,q_pp,q_nn,q_np,e_pn,e_pp,e_nn,e_np,r_pn,c_pn,r_np,c_np,s_pn,s_np;
  async_reset_fixture dut(.*);
  wire [27:0] outputs={q_pn,q_pp,q_nn,q_np,e_pn,e_pp,e_nn,e_np,r_pn,c_pn,r_np,c_np,s_pn,s_np};
  wire [1:0] rq_pn,rq_pp,rq_nn,rq_np,re_pn,re_pp,re_nn,re_np,rr_pn,rc_pn,rr_np,rc_np,rs_pn,rs_np;
  async_reset_fixture_reverse reversed(.clk(clk),.arst_n(arst_n),.arst_p(arst_p),.en(en),.data(data),
    .q_pn(rq_pn),.q_pp(rq_pp),.q_nn(rq_nn),.q_np(rq_np),.e_pn(re_pn),.e_pp(re_pp),.e_nn(re_nn),.e_np(re_np),
    .r_pn(rr_pn),.c_pn(rc_pn),.r_np(rr_np),.c_np(rc_np),.s_pn(rs_pn),.s_np(rs_np));
  wire [27:0] reverse_outputs={rq_pn,rq_pp,rq_nn,rq_np,re_pn,re_pp,re_nn,re_np,rr_pn,rc_pn,rr_np,rc_np,rs_pn,rs_np};
  integer file,phase=0,i,seed=32'h516ce17d;
  reg [31:0] random_bits;
  string filename;
  task record_phase;
    begin
      #10;
      if(outputs!==reverse_outputs)$fatal(1,"source process order changed RTL semantics");
      $fwrite(file,"%0d %0d %0d %0d %0d %0d %028b\n",phase,clk,arst_n,arst_p,en,data,outputs);
      phase=phase+1;
    end
  endtask
  task sample;
    input next_clk,next_n,next_p,next_en;
    input [1:0] next_data;
    begin
      // Physical feedback/enable gates need setup time. Set data and enable
      // with the clock held, while retaining the previous reset values.
      // The following clock/reset change remains one atomic input operation.
      if(next_clk!==clk && (next_en!==en || next_data!==data))begin
        en=next_en;data=next_data;record_phase();
      end
      clk=next_clk;arst_n=next_n;arst_p=next_p;en=next_en;data=next_data;
      record_phase();
    end
  endtask
  initial begin
    if(!$value$plusargs("OUTPUT=%s",filename))$fatal(1,"missing OUTPUT oracle path");
    file=$fopen(filename,"w");if(!file)$fatal(1,"cannot create oracle");
    $fwrite(file,"{\"top\":\"async_reset_fixture\",\"defined_after_phase\":5,\"inputs\":[\"clk\",\"arst_n\",\"arst_p\",\"en\",\"data\"],\"initial_inputs\":{\"clk\":%0d,\"arst_n\":1,\"arst_p\":0,\"en\":1,\"data\":2},\"outputs\":[[\"q_pn\",2],[\"q_pp\",2],[\"q_nn\",2],[\"q_np\",2],[\"e_pn\",2],[\"e_pp\",2],[\"e_nn\",2],[\"e_np\",2],[\"r_pn\",2],[\"c_pn\",2],[\"r_np\",2],[\"c_np\",2],[\"s_pn\",2],[\"s_np\",2]]}\n",INITIAL_CLK);
    // No prior reset. Only RTL-defined bits are compared until both edges and
    // their old-value cascades have sampled; startup X bits remain unspecified.
    sample(INITIAL_CLK,1,0,1,2);sample(!INITIAL_CLK,1,0,1,2);sample(INITIAL_CLK,1,0,1,2);
    sample(0,1,0,0,1);sample(1,1,0,0,1);sample(0,1,0,0,1);
    // Reset without an active clock, and release while the clock remains low.
    sample(0,0,1,0,0);sample(0,1,0,0,3);
    sample(0,1,0,1,3);sample(1,1,0,1,3);sample(1,1,0,1,0);
    // Assert/release at a held-high clock. Stored reset values must persist
    // after release, rather than exposing the pre-reset data again.
    sample(1,0,1,0,0);sample(1,0,1,1,2);sample(1,1,0,0,2);
    sample(1,1,0,1,1);sample(0,1,0,1,1);
    sample(0,0,1,0,1);sample(0,1,0,0,1);sample(1,1,0,0,1);
    sample(1,1,0,0,2);sample(0,1,0,0,2);
    // Distinct reset domains must not reset or clock one another.
    sample(0,0,0,1,3);sample(0,1,0,1,3);
    sample(0,1,1,0,0);sample(0,1,0,0,0);
    // Repeated reset pulses with no intervening clock cannot restore stale Q.
    for(i=0;i<5;i=i+1)begin
      sample(0,0,1,i[0],i[1:0]);sample(0,1,0,i[0],i[1:0]);
    end
    sample(0,1,0,1,2);
    // Assertion plus an active edge: reset wins even when enable is active.
    // Preload a different Q so ordinary downstream FFs expose NBA ordering.
    sample(0,1,0,1,3);sample(1,1,0,1,3);sample(0,1,0,1,3);
    sample(1,0,1,1,2);sample(1,1,0,1,2);
    // Release plus posedge and release plus negedge are explicit contracts.
    sample(0,0,1,1,2);sample(1,1,0,1,2);
    sample(1,0,1,0,2);sample(0,1,0,0,2);
    sample(1,1,0,0,2);sample(0,1,0,0,2);sample(1,1,0,0,2);
    sample(0,0,1,0,2);sample(0,1,0,0,2);
    // Disabled enables do not suppress asynchronous reset, and a later
    // disabled clock must retain the reset state after release.
    sample(0,0,1,0,1);sample(0,1,0,0,1);sample(1,1,0,0,1);
    sample(1,0,1,1,3);sample(1,1,0,1,3);sample(0,1,0,1,3);
    // Independently chosen data/control changes between edges, then a clock
    // transition with those controls stable. Both old-value cascades run.
    for(i=0;i<128;i=i+1)begin
      random_bits=$random(seed);
      sample(clk,random_bits[0],random_bits[1],random_bits[2],random_bits[4:3]);
      sample(!clk,arst_n,arst_p,en,data);
    end
    $fclose(file);$display("Independent async-reset oracle PASS: %0d phases",phase);$finish;
  end
endmodule
