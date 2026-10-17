// Compact functional RV32I: serialized byte fetch and operand reads, one ALU,
// iterative one-bit shifts, external byte memory. No RV32M/CSR/interrupt support.
module rv32i_core #(parameter [31:0] RESET_PC=32'd0)(
  input clk,input rst_n,input [7:0] imem_data,output [31:0] imem_addr,
  input [7:0] dmem_rdata,output [31:0] dmem_addr,output [7:0] dmem_wdata,
  output dmem_read,output dmem_write,output reg halted,output reg faulted,
  output reg [2:0] fault_code,output reg [1:0] halt_reason,output reg done,
  output [31:0] debug_pc,input [4:0] debug_reg,input [1:0] debug_byte,
  output [7:0] debug_data,output debug_valid,output retired);
  localparam FETCH=4'd0,READ1=4'd1,READ2=4'd2,EXECUTE=4'd3,SHIFT=4'd4,
    BRANCH_TARGET=4'd5,LOAD=4'd6,STORE=4'd7,PC_ADVANCE=4'd8;
  reg [3:0] state;
  reg [31:0] pc,instruction_pc,instruction,operand_a,operand_b,shift_value,memory_address;
  reg [1:0] byte_count;
  reg [4:0] shift_count;
  wire [6:0] opcode=instruction[6:0];
  wire [2:0] funct3=instruction[14:12];
  wire valid,shift;
  wire [2:0] decoded_alu;
  wire [1:0] shift_mode;
  wire [31:0] imm_i,imm_s,imm_b,imm_u,imm_j;
  rv32i_decode decode(.instruction(instruction),.valid(valid),.alu_op(decoded_alu),
    .shift(shift),.shift_mode(shift_mode),.imm_i(imm_i),.imm_s(imm_s),.imm_b(imm_b),.imm_u(imm_u),.imm_j(imm_j));
  wire [4:0] read_address=state==READ1 ? instruction[19:15] : instruction[24:20];
  wire [31:0] read_value;
  wire read_valid,write_ready;
  reg [31:0] alu_a,alu_b;
  reg [2:0] alu_operation;
  wire [31:0] alu_result;
  wire equal,signed_less,unsigned_less,alu_busy,alu_done;
  wire needs_alu=state==PC_ADVANCE || state==BRANCH_TARGET || state==EXECUTE && valid && !shift && opcode!=7'h73 && opcode!=7'h0f;
  wire execution_ready=!needs_alu || alu_done;
  wire alu_start=needs_alu && !alu_busy && !alu_done && !halted && !faulted;
  wire alu_consume=needs_alu && alu_done && (!write_register || write_ready) && rst_n && !halted && !faulted;
  wire [4:0] shift_amount=opcode==7'h13 ? instruction[24:20] : operand_b[4:0];
  wire [31:0] shifted=shift_mode==2'd0 ? {shift_value[30:0],1'b0} :
                        shift_mode==2'd1 ? {1'b0,shift_value[31:1]} : {shift_value[31],shift_value[31:1]};
  wire [1:0] last_byte=funct3[1:0]==2'd2 ? 2'd3 : funct3[0] ? 2'd1 : 2'd0;
  reg branch_taken;
  reg [31:0] write_value;
  wire jump_aligned=(opcode!=7'h6f && opcode!=7'h67) || (!alu_result[1] && (opcode==7'h67 || !alu_result[0]));
  wire write_exec=state==EXECUTE && valid && execution_ready && jump_aligned &&
    ((opcode==7'h33 || opcode==7'h13) && (!shift || shift_amount==0) ||
      opcode==7'h37 || opcode==7'h17 || opcode==7'h6f || opcode==7'h67);
  wire write_register=rst_n && !halted && !faulted && (write_exec || state==SHIFT && shift_count==1 || state==LOAD && byte_count==last_byte);
  rv32i_regfile rf(.clk(clk),.rst_n(rst_n),.we(write_register),.waddr(instruction[11:7]),.wdata(write_value),
    .raddr(read_address),.rdata(read_value),.read_valid(read_valid),.write_ready(write_ready),.debug_reg(debug_reg),.debug_byte(debug_byte),.debug_data(debug_data),.debug_valid(debug_valid));
  rv32i_alu alu(.clk(clk),.rst_n(rst_n),.start(alu_start),.consume(alu_consume),.busy(alu_busy),.done(alu_done),.op(alu_operation),.a(alu_a),.b(alu_b),.result(alu_result),
    .equal(equal),.signed_less(signed_less),.unsigned_less(unsigned_less));
  assign imem_addr=state==FETCH ? {pc[31:2],byte_count} : pc;
  assign debug_pc=pc;
  assign dmem_addr={memory_address[31:2],(memory_address[1:0]|byte_count)};
  assign dmem_wdata=operand_b[7:0];
  assign dmem_read=rst_n && state==LOAD && !halted && !faulted;
  assign dmem_write=rst_n && state==STORE && !halted && !faulted;
  assign retired=execution_ready && (!write_register || write_ready) && !halted && !faulted && (state==EXECUTE && valid && opcode!=7'h03 && opcode!=7'h23 &&
    !(shift && shift_amount!=0) && !(opcode==7'h63 && branch_taken) ||
    state==BRANCH_TARGET || state==SHIFT && shift_count==1 || (state==LOAD || state==STORE) && byte_count==last_byte);
  always @* begin
    alu_a=operand_a; alu_b=opcode==7'h13 || opcode==7'h03 || opcode==7'h67 ? imm_i :
                          opcode==7'h23 ? imm_s : operand_b;
    alu_operation=decoded_alu;
    if(opcode==7'h37) alu_b=imm_u;
    if(opcode==7'h17) begin alu_a=instruction_pc; alu_b=imm_u; end
    if(opcode==7'h6f) begin alu_a=instruction_pc; alu_b=imm_j; end
    if(state==PC_ADVANCE) begin alu_a=pc; alu_b=32'd4; alu_operation=3'd0; end
    if(state==BRANCH_TARGET) begin alu_a=instruction_pc; alu_b=imm_b; alu_operation=3'd0; end
    branch_taken=1'b0;
    case(funct3)
      3'd0: branch_taken=equal;
      3'd1: branch_taken=!equal;
      3'd4: branch_taken=signed_less;
      3'd5: branch_taken=!signed_less;
      3'd6: branch_taken=unsigned_less;
      3'd7: branch_taken=!unsigned_less;
      default: branch_taken=1'b0;
    endcase
    write_value=shift ? operand_a : alu_result;
    if(opcode==7'h6f || opcode==7'h67) write_value=pc;
    if(state==SHIFT) write_value=shifted;
    if(state==LOAD) begin
      case(funct3)
        3'd0: write_value={{24{dmem_rdata[7]}},dmem_rdata};
        3'd1: write_value={{16{dmem_rdata[7]}},dmem_rdata,operand_b[31:24]};
        3'd2: write_value={dmem_rdata,operand_b[31:8]};
        3'd4: write_value={24'd0,dmem_rdata};
        3'd5: write_value={16'd0,dmem_rdata,operand_b[31:24]};
        default: write_value=32'd0;
      endcase
    end
  end
  always @(posedge clk) begin
    if(!rst_n) begin
      state<=FETCH; pc<=RESET_PC; byte_count<=0; halted<=0; faulted<=0;
      fault_code<=0; halt_reason<=0; done<=0;
    end else if(!halted && !faulted && execution_ready && (!write_register || write_ready)) begin
      if(write_register && instruction[11:7]==5'd10) done<=write_value[0];
      case(state)
        FETCH: begin
          if(pc[1:0]!=0) begin faulted<=1; fault_code<=3; end
          else begin
            if(byte_count==0) instruction_pc<=pc;
            instruction<={imem_data,instruction[31:8]};
            byte_count<=byte_count+2'd1;
            if(byte_count==3) state<=PC_ADVANCE;
          end
        end
        PC_ADVANCE: begin pc<=alu_result;state<=READ1;end
        READ1: if(read_valid) begin operand_a<=read_value; state<=READ2; end
        READ2: if(read_valid) begin operand_b<=read_value; state<=EXECUTE; end
        EXECUTE: begin
          if(!valid) begin faulted<=1; fault_code<=1; end
          else if(opcode==7'h73) begin halted<=1; halt_reason<=instruction[20] ? 2'd2 : 2'd1; end
          else if(opcode==7'h63 && branch_taken) state<=BRANCH_TARGET;
          else if(opcode==7'h03 || opcode==7'h23) begin
            if((last_byte==3 && alu_result[1:0]!=0) || (last_byte==1 && alu_result[0])) begin faulted<=1; fault_code<=3; end
            else begin
              memory_address<=alu_result; byte_count<=0;
              if(opcode==7'h03) begin operand_b<=0; state<=LOAD; end else state<=STORE;
            end
          end else if(shift && shift_amount!=0) begin shift_value<=operand_a; shift_count<=shift_amount; state<=SHIFT; end
          else begin
            if(opcode==7'h6f || opcode==7'h67) begin
              if(alu_result[1] || (opcode==7'h6f && alu_result[0])) begin faulted<=1; fault_code<=3; end
              else pc<=opcode==7'h67 ? {alu_result[31:1],1'b0} : alu_result;
            end
            state<=FETCH;
          end
        end
        SHIFT: begin shift_value<=shifted; shift_count<=shift_count-5'd1; if(shift_count==1) state<=FETCH; end
        BRANCH_TARGET: begin
          if(alu_result[1:0]!=0) begin faulted<=1; fault_code<=3; end else begin pc<=alu_result; state<=FETCH; end
        end
        LOAD: begin
          operand_b<={dmem_rdata,operand_b[31:8]}; byte_count<=byte_count+2'd1;
          if(byte_count==last_byte) begin byte_count<=0; state<=FETCH; end
        end
        STORE: begin
          operand_b<={8'd0,operand_b[31:8]}; byte_count<=byte_count+2'd1;
          if(byte_count==last_byte) begin byte_count<=0; state<=FETCH; end
        end
      endcase
    end
  end
endmodule
