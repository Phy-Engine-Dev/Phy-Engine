#!/usr/bin/env python3
"""Compile a learned integer model directly into constant arithmetic gates.

The resulting core has no addressed coefficient ROM, coefficient bus, or
general multiplier. Each neuron is a fixed shift/add dot product. Neurons and
output argmax are scheduled one per cycle to keep the physical circuit small.
"""
import argparse
import hashlib
import json
from pathlib import Path
from model_contract import validate_model


def literal(value, bits):
    return ("-" if value < 0 else "") + f"{bits}'sd{abs(value)}"


def csd(value):
    """Minimal signed power-of-two expansion for a small integer coefficient."""
    sign = -1 if value < 0 else 1
    value = abs(value)
    result = []
    bit = 0
    while value:
        if value & 1:
            digit = 1 if value == 1 or value % 4 == 1 else -1
            result.append((sign * digit, bit))
            value -= digit
        value //= 2
        bit += 1
    return result


def shifted_sum(terms):
    if not terms:
        return "0"
    result = terms[0]
    for term in terms[1:]:
        result += " + " + term
    return result


def compile_core(weights, narrow=False):
    contract=validate_model(weights)
    h = contract['hidden']
    bits = contract['effective_weight_bits']
    frac = contract['weight_fraction_bits']
    assert h >= 2 and h & (h - 1) == 0
    assert weights["hidden_scale"] == 64
    assert weights["decoder"] == "conditional_previous_character_and_reply_position"
    assert "wc" in weights and "wp" in weights
    # Bound includes all H dot terms, six position biases and Wx/Bh. The round
    # increment is added before shifting. A signed accumulator must cover both.
    magnitude = 64 * (1 << (bits - 1)) * (h + 8) + (1 << (frac - 1))
    acc = magnitude.bit_length() + 1
    ni = (h - 1).bit_length()
    coefficients = {"hidden": set(), "hidden_next": set()}
    for matrix in (weights["wh"], weights["wc"]):
        for i in range(h):
            coefficients["hidden"].update((i, v) for v in matrix[i] if v)
    for i in range(h):
        coefficients["hidden_next"].update((i, weights["wo"][i][t]) for t in list(range(27)) + [28]
                                            if weights["wo"][i][t])

    def pname(bank, i, value):
        return f"p_{'h' if bank == 'hidden' else 'n'}_{i}_{'m' if value < 0 else 'p'}{abs(value)}"

    lines = [
        "// Generated fixed learned neural circuit. No coefficient memory or multiplier.",
        "module chat_lm #(",
        "    parameter integer MAX_REPLY = 64", 
        ") (input wire clk,input wire rst_n,input wire clear,",
        "    input wire input_valid,input wire [4:0] input_token,output wire input_ready,",
        "    input wire start_generate,output reg output_valid,output reg [4:0] output_token,",
        "    input wire output_ready,output wire busy);",
        f"    localparam integer HIDDEN={h},ACC_BITS={acc},WEIGHT_FRACTION={frac};",
        "    localparam [2:0] IDLE=0,STEP=1,COMMIT=2,LOGIT=3,WAIT_OUT=4;",
        "    reg [2:0] state;",
        "    reg [4:0] token,logit_token,best_token;",
        f"    reg [{ni-1}:0] neuron;",
        "    reg autoregressive;",
        "    reg [6:0] reply_count;",
        "    reg signed [6:0] hidden [0:HIDDEN-1];",
        "    reg signed [6:0] hidden_next [0:HIDDEN-1];",
        "    reg signed [ACC_BITS-1:0] best_score;",
        "    reg signed [ACC_BITS-1:0] recur_sum,context_sum,output_sum;",
        "    reg signed [ACC_BITS-1:0] embedding_sum,position_sum;",
        "    wire signed [ACC_BITS-1:0] accumulator = embedding_sum +",
        "        (autoregressive ? context_sum + position_sum : recur_sum);",
        f"    wire signed [ACC_BITS-1:0] rounded=(accumulator + {acc}'sd{1 << (frac-1)}) >>> WEIGHT_FRACTION;",
        "    wire signed [6:0] activation=(rounded > 63) ? 7'sd63 :",
        "        ((rounded < -64) ? -7'sd64 : rounded[6:0]);",
        "    wire better=logit_token==0 || output_sum>best_score;",
        "    integer j;",
        "    assign input_ready=state==IDLE;",
        "    assign busy=state!=IDLE;",
    ]
    for bank, pairs in coefficients.items():
        for i, value in sorted(pairs):
            name = pname(bank, i, value)
            extended = f"$signed({{{{{acc-7}{{{bank}[{i}][6]}}}},{bank}[{i}]}})"
            parts = []
            for sign, shift in csd(value):
                part = f"({extended} <<< {shift})" if shift else extended
                parts.append(("-" if sign < 0 else "") + part)
            lines.append(f"    wire signed [ACC_BITS-1:0] {name} = {shifted_sum(parts)};")

    def dot(matrix, column, bank):
        return shifted_sum([pname(bank, i, matrix[i][column]) for i in range(h) if matrix[i][column]])

    widths = {}
    for name, matrix, bank, select, count in [
        ("recur_sum", weights["wh"], "hidden", "neuron", h),
        ("context_sum", weights["wc"], "hidden", "neuron", h),
        ("output_sum", weights["wo"], "hidden_next", "logit_token", 30),
    ]:
        expressions = {}
        for col in range(count):
            if name == "output_sum" and col in (27, 29):
                continue
            value = dot(matrix, col, bank)
            if name == "output_sum":
                value = literal(weights["bo"][col] * 64, acc) + " + " + value
            # This bound holds for every Q6 hidden value, including -64, not
            # only the observed inference traces. The output row includes bias.
            bound = 64 * sum(abs(matrix[i][col]) for i in range(h))
            if name == "output_sum":
                bound += 64 * abs(weights["bo"][col])
            width = min(acc, max(2, bound.bit_length() + 1)) if narrow else acc
            widths[f"{name}_{col}"] = width
            row = f"row_{name}_{col}"
            lines.append(f"    wire signed [{width-1}:0] {row} = {value};")
            expressions[col] = row
        lines += ["    always @* begin", f"        {name}=0;", f"        case ({select})"]
        for col, expression in expressions.items():
            lines.append(f"            {col}: {name}={expression};")
        lines += ["            default: begin end", "        endcase", "    end"]

    lines += ["    always @* begin", "        embedding_sum=0;", "        case ({token,neuron})"]
    for t in range(30):
        for col in range(h):
            value = (weights["wx"][t][col] + weights["bh"][col]) * 64
            if value:
                lines.append(f"            {5+ni}'d{t*h+col}: embedding_sum={literal(value, acc)};")
    lines += ["            default: begin end", "        endcase", "    end"]
    position_expressions = {}
    for col in range(h):
        expr = shifted_sum([f"(reply_count[{b}] ? {literal(weights['wp'][b][col] * 64, acc)} : {acc}'sd0)"
                            for b in range(6) if weights["wp"][b][col]])
        bound = 64 * sum(abs(weights["wp"][b][col]) for b in range(6))
        width = min(acc, max(2, bound.bit_length() + 1)) if narrow else acc
        row = f"row_position_{col}"
        widths[row] = width
        lines.append(f"    wire signed [{width-1}:0] {row} = {expr};")
        position_expressions[col] = row
    lines += ["    always @* begin", "        position_sum=0;", "        case (neuron)"]
    for col, row in position_expressions.items():
        lines.append(f"            {col}: position_sum={row};")
    lines += ["            default: begin end", "        endcase", "    end"]

    reset_lines = ["            state<=STEP;token<=29;neuron<=0;logit_token<=0;",
                   "            best_token<=0;best_score<={1'b1,{(ACC_BITS-1){1'b0}}};",
                   "            autoregressive<=0;reply_count<=0;output_valid<=0;output_token<=0;",
                   "            for(j=0;j<HIDDEN;j=j+1) hidden[j]<=0;"]
    lines += ["    always @(posedge clk or negedge rst_n) begin", "        if (!rst_n) begin"] + reset_lines + [
              "        end else if (clear) begin"] + reset_lines + [
              "        end else begin", "            case(state)",
              "                IDLE: begin",
              "                    if(input_valid) begin token<=input_token;neuron<=0;autoregressive<=0;state<=STEP;end",
              "                    else if(start_generate) begin",
              "                        token<=27;neuron<=0;autoregressive<=1;reply_count<=0;state<=STEP;",
              "                    end", "                end",
              "                STEP: begin",
              "                    hidden_next[neuron]<=activation;",
              "                    if(neuron==HIDDEN-1) state<=COMMIT;else neuron<=neuron+1'b1;",
              "                end",
              "                COMMIT: begin",
              "                    if(!autoregressive) begin",
              "                        for(j=0;j<HIDDEN;j=j+1) hidden[j]<=hidden_next[j];",
              "                        state<=IDLE;",
              "                    end else begin",
              "                        logit_token<=0;best_token<=0;",
              "                        best_score<={1'b1,{(ACC_BITS-1){1'b0}}};state<=LOGIT;",
              "                    end", "                end",
              "                LOGIT: begin",
              "                    if(better) begin best_score<=output_sum;best_token<=logit_token;end",
              "                    if(logit_token==28) begin",
              "                        output_token<=(reply_count>=MAX_REPLY-1)?5'd28:(better?logit_token:best_token);",
              "                        output_valid<=1;state<=WAIT_OUT;",
              "                    end else logit_token<=(logit_token==26)?5'd28:logit_token+1'b1;",
              "                end",
              "                WAIT_OUT: if(output_ready) begin",
              "                    output_valid<=0;",
              "                    if(output_token==28) begin autoregressive<=0;state<=IDLE;end",
              "                    else begin token<=output_token;neuron<=0;reply_count<=reply_count+1'b1;state<=STEP;end",
              "                end",
              "                default: state<=IDLE;",
              "            endcase", "        end", "    end", "endmodule", ""]
    info = {"hidden": h, "weight_bits": bits, "weight_fraction_bits": frac, "acc_bits": acc,
            "fixed_products": sum(len(v) for v in coefficients.values()),
            "general_multipliers": 0, "coefficient_roms": 0,
            "input_compute_cycles": h + 1, "reply_compute_cycles": h + 1 + 28,
            "reply_token_interval_cycles_without_backpressure": h + 1 + 28 + 1,
            "nonzero_wh": sum(v != 0 for r in weights["wh"] for v in r),
            "nonzero_wc": sum(v != 0 for r in weights["wc"] for v in r),
            "nonzero_wo_visible": sum(weights["wo"][i][t] != 0 for i in range(h)
                                      for t in list(range(27)) + [28])}
    info["narrow_row_arithmetic"] = narrow
    info["model_contract"] = contract
    info["row_widths"] = widths
    return "\n".join(lines), info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--narrow", action="store_true", help="use proven per-row arithmetic widths")
    args = parser.parse_args()
    weights = json.loads(args.weights.read_text())
    core, info = compile_core(weights, args.narrow)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "chat_lm.v").write_text(core)
    (out / "weights.json").write_text(json.dumps(weights, indent=2) + "\n")
    base = args.repo.resolve() / "test/0035.chat_llm"
    import os
    top = (base / "chat_top.v").read_text().replace('`include "model/weights.v"\n', "")
    for name in ("chat_byte_input.v", "chat_byte_terminal.v"):
        top = top.replace('`include "' + name + '"', '`include "' + os.path.relpath(base / name, out) + '"')
    (out / "chat_top.v").write_text(top)
    info["weights_sha256"] = hashlib.sha256(args.weights.read_bytes()).hexdigest()
    info["core_sha256"] = hashlib.sha256(core.encode()).hexdigest()
    info["kind"] = "fixed learned model compiled into constant shift/add gates"
    (out / "architecture.json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
