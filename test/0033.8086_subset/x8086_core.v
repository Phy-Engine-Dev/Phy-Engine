// Functional multicycle 8086 instruction subset; not an original 8086 timing model.
// Fetch address is ((CS << 4) + IP) modulo 1 MiB. ROM responds combinationally.
module x8086_core #(parameter [15:0] RESET_CS=16'h0000, RESET_IP=16'h0000)(
  input clk, input rst_n, input [7:0] imem_data, output [19:0] imem_addr,
  output reg halted, output reg faulted, output reg [3:0] fault_code,
  output reg [15:0] cs, output reg [15:0] ip,
  output [15:0] ax, cx, dx, bx, sp, bp, si, di,
  output reg cf, output reg zf, output reg sf, output reg of,
  output retired);
  localparam FETCH=3'd0, MODRM=3'd1, IMM_LOW=3'd2, IMM_HIGH=3'd3, EXECUTE=3'd4, STOP=3'd5;
  reg [2:0] state;
  reg [7:0] opcode;
  reg [2:0] kind, alu_op, destination, source;
  reg [1:0] immediate_bytes;
  reg use_immediate, compare_only;
  reg [15:0] immediate;
  wire [7:0] decode_opcode = state==FETCH ? imem_data : opcode;
  wire decode_valid, decode_modrm, decode_compare, group_valid, group_compare;
  wire [1:0] decode_immediate;
  wire [2:0] decode_kind, decode_alu, group_op;
  x8086_decode decode(.opcode(decode_opcode),.modrm(imem_data),.valid(decode_valid),
    .modrm_required(decode_modrm),.immediate_bytes(decode_immediate),.kind(decode_kind),
    .alu_op(decode_alu),.compare_only(decode_compare),.group_valid(group_valid),
    .group_op(group_op),.group_compare(group_compare));
  wire [15:0] operand_a, register_b, operand_b, alu_result;
  wire alu_cf, alu_zf, alu_sf, alu_of;
  wire register_write = state==EXECUTE && (kind==3'd0 || kind==3'd1 || kind==3'd2 || kind==3'd3) && !compare_only;
  assign operand_b = (kind==3'd2 || kind==3'd3) ? 16'd1 : use_immediate ? immediate : register_b;
  x8086_regfile registers(.clk(clk),.rst_n(rst_n),.we(register_write),.waddr(destination),
    .wdata(alu_result),.raddr_a(destination),.raddr_b(source),.rdata_a(operand_a),.rdata_b(register_b),
    .ax(ax),.cx(cx),.dx(dx),.bx(bx),.sp(sp),.bp(bp),.si(si),.di(di));
  x8086_alu16 alu(.op(alu_op),.a(operand_a),.b(operand_b),.result(alu_result),
    .cf(alu_cf),.zf(alu_zf),.sf(alu_sf),.of(alu_of));
  assign imem_addr = {cs,4'b0000} + {4'b0000,ip};
  assign retired = state==EXECUTE || (state==FETCH && (decode_kind==3'd6 || decode_kind==3'd7) && decode_valid);
  always @(posedge clk) begin
    if (!rst_n) begin
      state<=FETCH; cs<=RESET_CS; ip<=RESET_IP; halted<=1'b0; faulted<=1'b0; fault_code<=4'd0;
      cf<=1'b0; zf<=1'b0; sf<=1'b0; of<=1'b0;
      opcode<=8'h90; kind<=3'd7; alu_op<=3'd5; destination<=3'd0; source<=3'd0;
      immediate_bytes<=2'd0; use_immediate<=1'b0; compare_only<=1'b0; immediate<=16'd0;
    end else begin
      case (state)
        FETCH: begin
          opcode<=imem_data; ip<=ip+16'd1;
          kind<=decode_kind; alu_op<=decode_alu; compare_only<=decode_compare;
          immediate_bytes<=decode_immediate; use_immediate<=decode_immediate!=2'd0;
          immediate<=16'd0; source<=3'd0;
          if (imem_data[7:3]==5'b10111 || decode_kind==3'd2 || decode_kind==3'd3) destination<=imem_data[2:0];
          else destination<=3'd0;
          if (!decode_valid) begin faulted<=1'b1; fault_code<=4'd1; state<=STOP; end
          else if (decode_kind==3'd6) begin halted<=1'b1; state<=STOP; end
          else if (decode_kind==3'd7) state<=FETCH;
          else if (decode_modrm) state<=MODRM;
          else if (decode_immediate!=2'd0) state<=IMM_LOW;
          else state<=EXECUTE;
        end
        MODRM: begin
          ip<=ip+16'd1;
          if (imem_data[7:6]!=2'b11) begin faulted<=1'b1; fault_code<=4'd2; state<=STOP; end
          else if (opcode==8'h81 || opcode==8'h83) begin
            if (!group_valid) begin faulted<=1'b1; fault_code<=4'd3; state<=STOP; end
            else begin destination<=imem_data[2:0]; alu_op<=group_op; compare_only<=group_compare; state<=IMM_LOW; end
          end else begin
            destination<=opcode[1] ? imem_data[5:3] : imem_data[2:0];
            source<=opcode[1] ? imem_data[2:0] : imem_data[5:3];
            state<=EXECUTE;
          end
        end
        IMM_LOW: begin
          ip<=ip+16'd1;
          if (immediate_bytes==2'd1) begin immediate<={{8{imem_data[7]}},imem_data}; state<=EXECUTE; end
          else begin immediate<={8'd0,imem_data}; state<=IMM_HIGH; end
        end
        IMM_HIGH: begin ip<=ip+16'd1; immediate<={imem_data,immediate[7:0]}; state<=EXECUTE; end
        EXECUTE: begin
          if (kind==3'd1 || kind==3'd2 || kind==3'd3) begin
            if (kind==3'd1) cf<=alu_cf; // INC/DEC preserve carry.
            zf<=alu_zf; sf<=alu_sf; of<=alu_of;
          end
          if (kind==3'd5 || (kind==3'd4 && (opcode==8'h74 ? zf : !zf))) ip<=ip+immediate;
          state<=FETCH;
        end
        default: state<=STOP;
      endcase
    end
  end
endmodule
