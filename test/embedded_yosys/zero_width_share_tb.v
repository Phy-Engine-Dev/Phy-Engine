module tb;
reg [7:0]a,b;reg sel;wire [7:0]y0,y1,y2;
zero_width_share dut(a,b,sel,y0,y1,y2);
integer i,j,k;reg [7:0]e0,e1,e2;integer checks=0;
initial begin
 for(k=0;k<2;k=k+1)begin
  for(i=0;i<256;i=i+1)begin
   for(j=0;j<256;j=j+1)begin
    a=i;b=j;sel=k;#1;
    e0=k?-a:0;e1=k?a+b:b;e2=k?a-b:a;
    if(y0!==e0||y1!==e1||y2!==e2)
     $fatal(1,"zero-width share semantic error a=%d b=%d sel=%d outputs=%h/%h/%h expected=%h/%h/%h",a,b,sel,y0,y1,y2,e0,e1,e2);
    checks=checks+3;
   end
  end
 end
 $display("ZERO_WIDTH_SHARE_SEMANTICS_PASS checks=%0d",checks);$finish;
end
endmodule
