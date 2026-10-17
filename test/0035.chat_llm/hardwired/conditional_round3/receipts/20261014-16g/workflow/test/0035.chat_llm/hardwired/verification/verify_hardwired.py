#!/usr/bin/env python3
"""Independent integer/RTL proof for the fixed-coefficient chat core.

Run on the SSH Linux test host.  Expected values below are computed directly
from the JSON tensor orientation, without importing training or RTL exporters.
Hierarchical writes are test instrumentation only; they add no hardware ports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import re
import subprocess
import time

ALPHABET = "abcdefghijklmnopqrstuvwxyz "
SEP, EOS, BOS = 27, 28, 29


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_weights(w, micro=False):
    h = w["hidden"]
    assert h >= 2 and (micro or h == 1 << (h - 1).bit_length())
    conditional=w.get("decoder") == "conditional_previous_character_and_reply_position"
    assert micro or conditional
    assert 1 <= w.get("weight_fraction_bits",0) <= 8
    assert 2 <= w.get("weight_bits",0) <= 8
    assert micro or (w["weight_fraction_bits"]==4 and w["weight_bits"]==5)
    shapes = {"wx": (30, h), "wh": (h, h), "wo": (h, 30)}
    if conditional:
        shapes.update({"wc":(h,h),"wp":(6,h)})
    values = []
    low,high=-(1<<(w["weight_bits"]-1)),(1<<(w["weight_bits"]-1))-1
    for name, (rows, columns) in shapes.items():
        assert len(w[name]) == rows and all(len(row) == columns for row in w[name]), name
        for i,row in enumerate(w[name]):
            for j,value in enumerate(row):
                fixed_identity=(micro and not conditional and name=="wh" and i==j and value==1<<w["weight_fraction_bits"])
                assert type(value) is int and (low<=value<=high or fixed_identity),(name,i,j,value,low,high)
                values.append(value)
    for name, size in (("bh", h), ("bo", 30)):
        assert len(w[name]) == size
        assert all(type(value) is int and low<=value<=high for value in w[name]),name
        values.extend(w[name])
    return h


def dot(matrix, vector, destination):
    return sum(matrix[source][destination] * value for source, value in enumerate(vector))


def step(w, vector, token, position=None):
    h = len(vector)
    fraction=w["weight_fraction_bits"]
    result, accumulators = [], []
    for j in range(h):
        acc = 64 * (w["wx"][token][j] + w["bh"][j])
        acc += dot(w["wc"] if position is not None else w["wh"], vector, j)
        if position is not None:
            acc += 64 * sum(w["wp"][bit][j] for bit in range(6) if (position >> bit) & 1)
        accumulators.append(acc)
        result.append(max(-64, min(63, (acc + (1<<(fraction-1))) // (1<<fraction))))
    return result, accumulators


def scores(w, vector):
    return [64 * w["bo"][t] + dot(w["wo"], vector, t) for t in range(30)]


def arithmetic_bounds(w, core_text):
    """Prove accumulator and optional row widths for every possible Q6 input."""
    match = re.search(r"ACC_BITS\s*=\s*(\d+)", core_text)
    assert match, "core has no explicit accumulator width"
    acc_bits = int(match.group(1))
    minimum, maximum = -(1 << (acc_bits-1)), (1 << (acc_bits-1))-1
    row_widths = {name: int(msb)+1 for msb,name in
                  re.findall(r"wire\s+signed\s*\[\s*(\d+)\s*:\s*0\s*\]\s*(row_\w+)", core_text)}
    rows = []
    conditional=w.get("decoder")=="conditional_previous_character_and_reply_position"
    round_bias=1<<(w["weight_fraction_bits"]-1)
    def interval(matrix, col):
        return (sum(min(-64*row[col],63*row[col]) for row in matrix),
                sum(max(-64*row[col],63*row[col]) for row in matrix))
    def checked(name, low, high):
        width = row_widths.get(name, acc_bits)
        assert -(1 << (width-1)) <= low <= high <= (1 << (width-1))-1, (name,low,high,width)
        rows.append({"row":name,"bits":width,"minimum":low,"maximum":high})
    total_min, total_max = 0, 0
    for j in range(w["hidden"]):
        rec_low, rec_high = interval(w["wh"],j)
        checked(f"row_recur_sum_{j}",rec_low,rec_high)
        projections=[(rec_low,rec_high)]
        if conditional:
            ctx_low, ctx_high = interval(w["wc"],j)
            pos_low = 64*sum(min(row[j],0) for row in w["wp"])
            pos_high = 64*sum(max(row[j],0) for row in w["wp"])
            checked(f"row_context_sum_{j}",ctx_low,ctx_high)
            checked(f"row_position_{j}",pos_low,pos_high)
            projections.append((ctx_low+pos_low,ctx_high+pos_high))
        for token in range(30):
            bias=64*(w["wx"][token][j]+w["bh"][j])
            for low,high in ((bias+low,bias+high) for low,high in projections):
                assert minimum <= low and high+round_bias <= maximum,(j,token,low,high,acc_bits)
                total_min=min(total_min,low)
                total_max=max(total_max,high+round_bias)
    for token in list(range(27))+[EOS]:
        low,high=interval(w["wo"],token)
        bias=64*w["bo"][token]
        checked(f"row_output_sum_{token}",low+bias,high+bias)
        total_min=min(total_min,low+bias)
        total_max=max(total_max,high+bias)
    return {"passed":True,"accumulator_bits":acc_bits,
            "all_q6_input_minimum":total_min,"all_q6_input_maximum_with_rounding":total_max,
            "row_widths_proven":len(rows),"rows":rows}


def signed_power_terms(coefficient):
    """Independent canonical signed-power expansion; verify the integer sum."""
    sign=-1 if coefficient<0 else 1
    value=abs(coefficient)
    terms=[]
    shift=0
    while value:
        if value & 1:
            digit=1 if value==1 else 2-value%4
            terms.append((sign*digit,shift))
            value-=digit
        value >>= 1
        shift+=1
    assert sum(digit*(1<<shift) for digit,shift in terms)==coefficient
    return terms


def micro_groups(w,residual_init_folded=False):
    names=[(0,"wh",range(w["hidden"])),(2,"wo",list(range(27))+[EOS])]
    if w.get("decoder") == "conditional_previous_character_and_reply_position":
        names.append((1,"wc",range(w["hidden"])))
    return {mode:{row:[(i,sign,shift) for i,values in enumerate(w[name]) if not(residual_init_folded and mode==0 and i==row)
                      for sign,shift in signed_power_terms(values[row])]
                  for row in columns} for mode,name,columns in names}


def micro_bounds(w,core_text,residual_init_folded=False):
    """Prove every CSD prefix, including correlated repeated input terms."""
    acc_bits=int(re.search(r"ACC_BITS\s*=\s*(\d+)",core_text).group(1))
    operand_bits=int(re.search(r"OPERAND_BITS\s*=\s*(\d+)",core_text).group(1))
    low_bound,high_bound=-(1<<(acc_bits-1)),(1<<(acc_bits-1))-1
    low_operand,high_operand=-(1<<(operand_bits-1)),(1<<(operand_bits-1))-1
    minimum,maximum=0,0
    prefixes=0
    round_bias=1<<(w["weight_fraction_bits"]-1)
    rows=[]
    groups=micro_groups(w,residual_init_folded)
    for mode,group in groups.items():
        for row,terms in group.items():
            if mode==2:
                bias_low=bias_high=64*w["bo"][row]
            else:
                biases=[64*(values[row]+w["bh"][row]) for values in w["wx"]]
                bias_low,bias_high=min(biases),max(biases)
                if mode==1:
                    bias_low+=64*sum(min(values[row],0) for values in w["wp"])
                    bias_high+=64*sum(max(values[row],0) for values in w["wp"])
            combined=[0]*w["hidden"]
            if residual_init_folded and mode==0:
                combined[row]=1<<w["weight_fraction_bits"]
                assert low_operand<=-64*combined[row]<=63*combined[row]<=high_operand
                bias_low+=min(-64*combined[row],63*combined[row])
                bias_high+=max(-64*combined[row],63*combined[row])
                # Track the diagonal separately after including it in the
                # initial range; remaining row terms are all off diagonal.
                combined[row]=0
                prefixes+=1
            row_min,row_max=bias_low,bias_high
            assert low_bound<=bias_low<=bias_high<=high_bound
            for index,sign,shift in terms:
                assert low_operand <= -64*(1<<shift) <= 63*(1<<shift) <= high_operand
                combined[index]+=sign*(1<<shift)
                low=bias_low+sum(min(-64*v,63*v) for v in combined)
                high=bias_high+sum(max(-64*v,63*v) for v in combined)
                assert low_bound<=low<=high<=high_bound,(mode,row,prefixes,low,high,acc_bits)
                row_min=min(row_min,low)
                row_max=max(row_max,high)
                prefixes+=1
            if mode!=2:
                assert row_max+round_bias<=high_bound
                row_max+=round_bias
            minimum=min(minimum,row_min)
            maximum=max(maximum,row_max)
            rows.append({"mode":mode,"row":row,"minimum_prefix":row_min,"maximum_prefix_with_rounding":row_max,"microterms":len(terms)})
    if 1 in groups:
        for row in range(w["hidden"]):
            biases=[64*(values[row]+w["bh"][row]) for values in w["wx"]]
            low,high=min(biases),max(biases)
            for values in w["wp"]:
                operand=64*values[row]
                assert low_operand<=operand<=high_operand
                low+=min(operand,0)
                high+=max(operand,0)
                assert low_bound<=low<=high<=high_bound
                prefixes+=1
    return {"passed":True,"accumulator_bits":acc_bits,"operand_bits":operand_bits,
            "prefixes_proven":prefixes,"all_q6_input_minimum":minimum,
            "all_q6_input_maximum_with_rounding":maximum,"rows":rows}


def reply(w, prompt, cap=64):
    conditional=w.get("decoder") == "conditional_previous_character_and_reply_position"
    context = [0] * w["hidden"]
    for token in [BOS] + [ALPHABET.index(c) for c in prompt] + [SEP]:
        context, _ = step(w, context, token)
    tokens, previous, live_hidden = [], SEP, context
    for position in range(cap):
        decoder, _ = step(w, context, previous, position) if conditional else (live_hidden, None)
        logits = scores(w, decoder)
        winner = max(list(range(27)) + [EOS], key=lambda t: logits[t])
        forced = position == cap - 1
        token = EOS if forced else winner
        tokens.append(token)
        if token == EOS:
            return context, tokens, forced and winner != EOS
        previous = token
        if not conditional:
            live_hidden,_=step(w,live_hidden,token)
    raise AssertionError("EOS deadline failed")


def packed(values, width=7):
    number = sum((value & ((1 << width) - 1)) << (width * j) for j, value in enumerate(values))
    bits = width * len(values)
    return f"{bits}'h{number:0{(bits+3)//4}x}"


def lit(value, width=32):
    return f"-{width}'sd{-value}" if value < 0 else f"{width}'sd{value}"


def make_tb(w, vectors, prompts, output, projection_names, core_text, lanes=None, micro=False,residual_init_folded=False,fast_output=False,row_chunks=False,factor_embedding=False):
    h = w["hidden"]
    fraction=w["weight_fraction_bits"]
    divisor=1<<fraction
    round_bias=1<<(fraction-1)
    conditional=w.get("decoder") == "conditional_previous_character_and_reply_position"
    body = []
    lane_tasks = ""
    product_declarations = re.findall(r"wire\s+signed\s*\[\s*(\d+)\s*:\s*0\s*\]\s*(p_([hn])_(\d+)_([mp])(\d+))",core_text)
    product_lines=[]
    for msb,name,bank,index,sign,magnitude in product_declarations:
        coefficient=int(magnitude)*(-1 if sign=="m" else 1)
        low=min(-64*coefficient,63*coefficient)
        high=max(-64*coefficient,63*coefficient)
        assert -(1<<int(msb)) <= low <= high <= (1<<int(msb))-1,(name,msb,low,high)
        product_lines.append(f'                if($signed(dut.{name}) !== value*({coefficient})) $fatal(1,"constant product {name} value=%0d expected=%0d actual=%0d",value,value*({coefficient}),$signed(dut.{name})); product_checks=product_checks+1;')
    product_task=f'''
    task exhaustive_products;
        integer value,element;
        begin
            wait_idle; @(negedge clk); clock_enabled=0; clk=0;
            for(value=-64;value<=63;value=value+1) begin
                for(element=0;element<H;element=element+1) begin dut.hidden[element]=value; dut.hidden_next[element]=value; end
                #1;
{chr(10).join(product_lines)}
            end
            clock_enabled=1;
        end
    endtask
'''
    body.append("        exhaustive_products;")
    if micro:
        groups=micro_groups(w,residual_init_folded)
        acc_bits=int(re.search(r"ACC_BITS\s*=\s*(\d+)",core_text).group(1))
        operand_bits=int(re.search(r"OPERAND_BITS\s*=\s*(\d+)",core_text).group(1))
        lane_tasks = '''
    task math_begin;
        begin wait_idle; @(negedge clk); clock_enabled=0; clk=0; end
    endtask
    task math_end;
        begin dut.state=dut.IDLE; dut.autoregressive=0; dut.term_index=0; clock_enabled=1; end
    endtask
    task micro_case(input integer mode,input integer row,input integer phase,input [5:0] position,input signed [31:0] expected_operand,input integer negative,input integer final_term,input signed [31:0] prefix,input signed [31:0] expected_sum);
        begin
            dut.state=(mode==3)?dut.POSITION:((mode==2)?dut.OUT_MAC:dut.MAC);
            dut.autoregressive=mode==1; dut.neuron=row; dut.logit_token=row;
            dut.term_index=phase; dut.reply_count=position; dut.accumulator=prefix; #1;
            if($signed(dut.operand) !== expected_operand) $fatal(1,"micro operand mismatch mode=%0d row=%0d term=%0d expected=%0d actual=%0d",mode,row,phase,expected_operand,$signed(dut.operand));
            if(dut.subtract_term !== (negative!=0) || dut.last_term !== (final_term!=0)) $fatal(1,"micro sign/deadline mismatch mode=%0d row=%0d term=%0d",mode,row,phase);
            if($signed(dut.accumulated) !== expected_sum) $fatal(1,"micro prefix mismatch mode=%0d row=%0d term=%0d expected=%0d actual=%0d",mode,row,phase,expected_sum,$signed(dut.accumulated));
            dot_checks=dot_checks+4; product_checks=product_checks+1;
        end
    endtask
    task carry_case(input signed [31:0] value,input signed [31:0] addend,input integer negative,input signed [31:0] expected);
        begin dut.state=dut.IDLE; #1; dut.accumulator=value; force dut.operand=addend; force dut.subtract_term=negative!=0; #1;
            if($signed(dut.accumulated) !== expected) $fatal(1,"shared carry mismatch acc=%0d operand=%0d negative=%0d expected=%0d actual=%0d",value,addend,negative,expected,$signed(dut.accumulated));
            carry_checks=carry_checks+1;
            release dut.operand; release dut.subtract_term; #1;
        end
    endtask
    task embedding_case(input [4:0] value,input integer row,input signed [31:0] expected);
        begin dut.token=value; dut.neuron=row; #1;
            if($signed(dut.embedding_sum) !== expected) $fatal(1,"embedding+bias mismatch token=%0d row=%0d",value,row);
            dot_checks=dot_checks+1;
        end
    endtask
    task bias_case(input [4:0] value,input signed [31:0] expected);
        begin dut.logit_token=value; #1;
            if($signed(dut.output_bias) !== expected) $fatal(1,"output bias mismatch token=%0d",value);
            dot_checks=dot_checks+1;
        end
    endtask
'''
        if residual_init_folded:
            lane_tasks+=f'''
    task init_residual_case(input [4:0] value,input integer row,input signed [31:0] expected_embedding,input signed [31:0] expected_operand,input signed [31:0] expected_sum);
        begin
            dut.state=dut.INIT; dut.token=value; dut.neuron=row; #1;
            if($signed(dut.adder_a) !== expected_embedding) $fatal(1,"residual INIT adder_a token=%0d row=%0d",value,row);
            if(dut.source_valid !== 1 || dut.source_neuron !== row || dut.source_shift !== {fraction}) $fatal(1,"residual INIT source selection row=%0d",row);
            if(dut.subtract_term !== 0 || $signed(dut.operand) !== expected_operand) $fatal(1,"residual INIT signed operand row=%0d",row);
            if($signed(dut.accumulated) !== expected_sum) $fatal(1,"residual INIT sum row=%0d expected=%0d actual=%0d",row,expected_sum,$signed(dut.accumulated));
            dot_checks=dot_checks+6; product_checks=product_checks+1;
        end
    endtask
'''
        def micro_vector_calls(vector):
            result=[]
            if residual_init_folded:
                for row in range(h):
                    embedding=64*(w['wx'][0][row]+w['bh'][row])
                    operand=vector[row]*divisor
                    result.append(f"        init_residual_case(0,{row},{lit(embedding)},{lit(operand)},{lit(embedding+operand)});")
            for mode,group in groups.items():
                for row,terms in group.items():
                    prefix=64*(w['bo'][row] if mode==2 else w['wx'][0][row]+w['bh'][row])
                    if residual_init_folded and mode==0:
                        prefix+=vector[row]*divisor
                    if not terms:
                        result.append(f"        micro_case({mode},{row},0,0,0,0,1,{lit(prefix)},{lit(prefix)});")
                    for phase,(index,sign,shift) in enumerate(terms):
                        operand=vector[index]*(1<<shift)
                        expected=prefix+sign*operand
                        result.append(f"        micro_case({mode},{row},{phase},0,{lit(operand)},{int(sign<0)},{int(phase==len(terms)-1)},{lit(prefix)},{lit(expected)});")
                        prefix=expected
            return result
        body.append("        math_begin;")
        for token in range(32):
            body.append(f"        bias_case({token},{lit(0 if token>=30 or token in (SEP,BOS) else 64*w['bo'][token])});")
            for j in range(1<<(h-1).bit_length()):
                expected=64*(w['wx'][token][j]+w['bh'][j]) if token<30 and j<h else 0
                body.append(f"        embedding_case({token},{j},{lit(expected)});")
        if conditional:
            for position in range(64):
                for j in range(h):
                    prefix=64*(w['wx'][0][j]+w['bh'][j])
                    for bit in range(6):
                        operand=64*w['wp'][bit][j] if position&(1<<bit) else 0
                        body.append(f"        micro_case(3,{j},{bit},{position},{lit(operand)},0,{int(bit==5)},{lit(prefix)},{lit(prefix+operand)});")
                        prefix+=operand
        for value in range(-64,64):
            vector=[value]*h
            body.append(f"        inject_context({packed(vector)}); inject_decoder({packed(vector)});")
            body.extend(micro_vector_calls(vector))
        raw_rng=random.Random(0xCADD)
        boundary_acc=[-(1<<(acc_bits-1)),-1,0,1,(1<<(acc_bits-1))-1]
        boundary_operand=[-(1<<(operand_bits-1)),-1,0,1,(1<<(operand_bits-1))-1]
        raw_cases=[(a,b,s) for a in boundary_acc for b in boundary_operand for s in (0,1)]
        raw_cases.extend((raw_rng.randrange(-(1<<(acc_bits-1)),1<<(acc_bits-1)),
                          raw_rng.randrange(-(1<<(operand_bits-1)),1<<(operand_bits-1)),
                          raw_rng.randrange(2)) for _ in range(512))
        for a,b,sign in raw_cases:
            expected=(a+(-b if sign else b))&((1<<acc_bits)-1)
            if expected&(1<<(acc_bits-1)):
                expected-=1<<acc_bits
            body.append(f"        carry_case({lit(a)},{lit(b)},{sign},{lit(expected)});")
        body.append("        math_end;")
    elif lanes:
        visible = list(range(27))+[EOS]
        matrices=[(0,"wh"),(2,"wo")]+([(1,"wc")] if conditional else [])
        groups = {mode: {j: [(i,row[j]) for i,row in enumerate(w[name]) if row[j]]
                         for j in (visible if name == "wo" else range(h))}
                  for mode,name in matrices}
        chunks = max(1, math.ceil(max(len(row) for group in groups.values() for row in group.values())/lanes))
        position_chunks = math.ceil(6/lanes) if conditional else 0
        lane_comparisons = "\n".join(
            f'            if($signed(dut.lane_{i}) !== $signed(expected_lanes[{i*12}+:12])) $fatal(1,"lane value mismatch mode=%0d row=%0d chunk=%0d lane={i} expected=%0d actual=%0d",mode,row,phase,$signed(expected_lanes[{i*12}+:12]),$signed(dut.lane_{i}));'
            for i in range(lanes))
        lane_tasks = f'''
    task math_begin;
        begin wait_idle; @(negedge clk); clock_enabled=0; clk=0; end
    endtask
    task math_end;
        begin dut.state=dut.IDLE; dut.autoregressive=0; dut.chunk=0; clock_enabled=1; end
    endtask
    task lane_case(input integer mode,input integer row,input integer phase,input [5:0] position,input [{lanes*12-1}:0] expected_lanes,input signed [31:0] expected_sum);
        begin
            dut.state=(mode==3)?dut.POSITION:((mode==2)?dut.OUT_MAC:dut.MAC);
            dut.autoregressive=mode==1; dut.neuron=row; dut.logit_token=row;
            dut.chunk=phase; dut.reply_count=position; #1;
{lane_comparisons}
            if($signed(dut.lane_sum) !== expected_sum) $fatal(1,"lane sum mismatch mode=%0d row=%0d chunk=%0d expected=%0d actual=%0d",mode,row,phase,expected_sum,$signed(dut.lane_sum));
            dot_checks=dot_checks+{lanes}+1;
        end
    endtask
    task embedding_case(input [4:0] value,input integer row,input signed [31:0] expected);
        begin dut.token=value; dut.neuron=row; #1;
            if($signed(dut.embedding_sum) !== expected) $fatal(1,"embedding+bias mismatch token=%0d row=%0d",value,row);
            dot_checks=dot_checks+1;
        end
    endtask
    task bias_case(input [4:0] value,input signed [31:0] expected);
        begin dut.logit_token=value; #1;
            if($signed(dut.output_bias) !== expected) $fatal(1,"output bias mismatch token=%0d",value);
            dot_checks=dot_checks+1;
        end
    endtask
'''
        if re.search(r"\boperator_0\b",core_text):
            product_bits=int(re.search(r"PRODUCT_BITS\s*=\s*(\d+)",core_text).group(1))
            reachable_coefficients={value for group in groups.values() for edges in group.values() for _,value in edges}
            controls=[]
            checks=[]
            releases=[]
            for lane in range(lanes):
                controls.append(f"            force dut.operator_{lane}=operation; force dut.negative_{lane}=negative!=0;")
                checks.append(f"            if($signed(dut.lane_{lane}) !== expected) $fatal(1,\"shared operator lane={lane} op=%0d negative=%0d expected=%0d actual=%0d\",operation,negative,expected,$signed(dut.lane_{lane}));")
                releases.append(f"            release dut.operator_{lane}; release dut.negative_{lane};")
            lane_tasks+=f'''
    task shared_operator_case(input integer operation,input integer negative,input signed [31:0] expected);
        begin
            dut.state=dut.IDLE; #1;
{chr(10).join(controls)}
            #1;
{chr(10).join(checks)}
            shared_operator_checks=shared_operator_checks+{lanes};
{chr(10).join(releases)}
            #1;
        end
    endtask
'''
            body.append("        math_begin;")
            for value in range(-64,64):
                body.append(f"        inject_context({packed([value]*h)});")
                for operator in range(5):
                    for negative in (0,1):
                        expected=value*operator*(-1 if negative else 1)
                        coefficient=operator*(-1 if negative else 1)
                        if coefficient not in reachable_coefficients:
                            # The compiler may narrow products to reachable
                            # coefficients. Forced impossible control pairs
                            # follow the signed word's modular representation.
                            expected&=(1<<product_bits)-1
                            if expected&(1<<(product_bits-1)):
                                expected-=1<<product_bits
                        body.append(f"        shared_operator_case({operator},{negative},{lit(expected)});")
            body.append("        math_end;")
        body.append("        math_begin;")
        for token in range(32):
            body.append(f"        bias_case({token},{lit(0 if token>=30 or token in (SEP,BOS) else 64*w['bo'][token])});")
            for j in range(1<<(h-1).bit_length()):
                expected=64*(w['wx'][token][j]+w['bh'][j]) if token<30 and j<h else 0
                body.append(f"        embedding_case({token},{j},{lit(expected)});")
        for position in range(64):
            for j in range(h):
                for phase in range(position_chunks):
                    values = [64*w['wp'][bit][j] if bit<6 and position&(1<<bit) else 0
                              for bit in range(phase*lanes,(phase+1)*lanes)]
                    body.append(f"        lane_case(3,{j},{phase},{position},{packed(values,12)},{lit(sum(values))});")
        body.append("        math_end;")
    if factor_embedding:
        lane_tasks+='''
    task factored_embedding_case(input [4:0] value,input integer row,input signed [31:0] expected_weight,input signed [31:0] expected_bias);
        begin
            dut.token=value;dut.neuron=row;#1;
            if($signed(dut.embedding_weight) !== expected_weight || $signed(dut.embedding_bias) !== expected_bias)
                $fatal(1,"factored Wx/Bh lookup token=%0d row=%0d",value,row);
            if($signed(dut.embedding_added) !== expected_weight+expected_bias || $signed(dut.embedding_extended) !== expected_weight+expected_bias)
                $fatal(1,"factored signed addition/extension token=%0d row=%0d",value,row);
            dot_checks=dot_checks+4;
        end
    endtask
'''
        body.append("        math_begin;")
        for token in range(32):
            for j in range(1<<(h-1).bit_length()):
                wx=w['wx'][token][j] if token<30 and j<h else 0
                bh=w['bh'][j] if token<30 and j<h else 0
                body.append(f"        factored_embedding_case({token},{j},{lit(wx)},{lit(bh)});")
        body.append("        math_end;")
    arithmetic = {"hidden_components": 0, "negative_half_ties": 0,
                  "positive_half_ties": 0, "saturate_low": 0, "saturate_high": 0}
    for case, vector in enumerate(vectors):
        if lanes or micro:
            body.append("        math_begin;")
        body.append(f"        inject_context({packed(vector)}); inject_decoder({packed(vector)});")
        if micro:
            body.extend(micro_vector_calls(vector))
            body.append("        math_end;")
        elif lanes:
            for mode,group in groups.items():
                for row,edges in group.items():
                    for phase in range(chunks):
                        values=[vector[i]*value for i,value in edges[phase*lanes:(phase+1)*lanes]]
                        values += [0]*(lanes-len(values))
                        body.append(f"        lane_case({mode},{row},{phase},0,{packed(values,12)},{lit(sum(values))});")
            body.append("        math_end;")
        else:
            for j in range(h):
                body.append(f"        dot_neuron({j}, {lit(dot(w['wh'], vector, j))}, {lit(dot(w['wc'], vector, j))});")
            for t in range(30):
                expected_score = 0 if t in (SEP, BOS) else 64*w['bo'][t]+dot(w['wo'], vector, t)
                body.append(f"        dot_logit({t}, {lit(expected_score)});")
        token = case % 30
        expected, accs = step(w, vector, token)
        body.append(f"        encode_case({token}, {packed(expected)});")
        for acc in accs:
            arithmetic["hidden_components"] += 1
            arithmetic["negative_half_ties"] += int(acc < 0 and acc % divisor == round_bias)
            arithmetic["positive_half_ties"] += int(acc >= 0 and acc % divisor == round_bias)
            arithmetic["saturate_low"] += int((acc + round_bias) // divisor < -64)
            arithmetic["saturate_high"] += int((acc + round_bias) // divisor > 63)

    # Selected row/activation controls are independent of current FSM state.
    # Exercise every previous-token and position combination with random context.
    decoder_cases = []
    for position in range(64):
        for token in range(30):
            vector = vectors[(position * 30 + token) % len(vectors)]
            expected, accs = step(w, vector, token, position if conditional else None)
            decoder_cases.append((vector, token, position, expected, accs))
            logits=scores(w,expected)
            winner=EOS if position==63 else max(list(range(27))+[EOS],key=lambda t:logits[t])
            body.append(f"        decoder_math_case({packed(vector)}, {token}, {position}, {packed(expected)}, {winner});")
            for acc in accs:
                arithmetic["hidden_components"] += 1
                arithmetic["negative_half_ties"] += int(acc < 0 and acc % divisor == round_bias)
                arithmetic["positive_half_ties"] += int(acc >= 0 and acc % divisor == round_bias)
                arithmetic["saturate_low"] += int((acc + round_bias) // divisor < -64)
                arithmetic["saturate_high"] += int((acc + round_bias) // divisor > 63)

    bos, _ = step(w, [0] * h, BOS)
    body.append(f"        restart(0, {packed(bos)});")
    rng = random.Random(3516)
    hidden = bos
    sequential_tokens = list(range(30)) + [rng.randrange(30) for _ in range(150)]
    for token in sequential_tokens:
        hidden, _ = step(w, hidden, token)
        body.append(f"        encode_case({token}, {packed(hidden)});")

    prompt_reports = []
    for pindex, prompt in enumerate(prompts):
        body.append(f"        restart({pindex % 2}, {packed(bos)});")
        context = bos
        for token in [ALPHABET.index(c) for c in prompt] + [SEP]:
            context, _ = step(w, context, token)
            body.append(f"        encode_case({token}, {packed(context)});")
        _, tokens, forced = reply(w, prompt)
        previous = SEP
        live_hidden=context
        body.append(f"        begin_generation({pindex});")
        for position, token in enumerate(tokens):
            if conditional:
                decoder,_=step(w,context,previous,position)
            else:
                if position:
                    live_hidden,_=step(w,live_hidden,previous)
                decoder=live_hidden
            body.append(f"        accept_token({token}, {packed(decoder)}, {position}, {pindex});")
            body.append(f"        check_context({packed(context if conditional else decoder)});")
            previous = token
        body.append("        finish_generation;")
        prompt_reports.append({"prompt": prompt, "tokens": tokens, "forced_eos": forced})

    # Abort real work at multiple offsets, including one cycle before/after
    # hidden and argmax transitions. Each restart consumes the real BOS again.
    abort_offsets=(0, 1, 2, h-1, h, h+1, h+2, h+10, h+29, h+35)
    if micro:
        enc=sum(2+max(1,len(row)) for row in groups[0].values())+1
        out=sum(2+max(1,len(row)) for row in groups[2].values())
        first=out+(sum(2+max(1,len(row)) for row in groups[1].values())+6*h+1 if conditional else 0)+1
        abort_offsets=(0,1,2,h-1,h,enc-1,enc,first-1,first,first+7)
    elif lanes:
        if fast_output:
            input_counts={row:max(1,math.ceil(len(edges)/lanes)) for row,edges in groups[0].items()}
            output_counts={row:max(1,math.ceil(len(edges)/lanes)) for row,edges in groups[2].items()}
            enc=(sum(count+2 for count in input_counts.values()) if row_chunks else h*(max(input_counts.values())+2))+1
            first=(sum(output_counts.values()) if row_chunks else 28*max(output_counts.values()))+1
        else:
            input_match=re.search(r"(?<!OUT_)MAC:begin accumulator<=accumulator\+lane_sum;if\(chunk==(\d+)\)state<=ACT",core_text)
            output_match=re.search(r"OUT_MAC:begin accumulator<=accumulator\+lane_sum;if\(chunk==(\d+)\)state<=OUT_CHECK",core_text)
            assert input_match and output_match,"lane FSM chunk deadlines are not explicit"
            input_chunks=int(input_match.group(1))+1
            output_chunks=int(output_match.group(1))+1
            enc=h*(input_chunks+2)+1
            first=28*(output_chunks+2)+(h*(input_chunks+position_chunks+2)+1 if conditional else 0)+1
        abort_offsets=(0,1,2,h-1,h,enc-1,enc,first-1,first,first+7)
    for offset in abort_offsets:
        body.append(f"        abort_case({offset}, 0, {packed(bos)});")
        body.append(f"        abort_case({offset}, 1, {packed(bos)});")

    # Repeated generate with zero downstream ready must have no side effects.
    context, tokens, _ = reply(w, "hi")
    body.append(f"        restart(0, {packed(bos)});")
    intermediate = bos
    for token in [7, 8, SEP]:
        intermediate, _ = step(w, intermediate, token)
        body.append(f"        encode_case({token}, {packed(intermediate)});")
    body.append("        begin_generation(-1); wait_output;")
    body.append("        @(negedge clk); held_token=output_token; start_generate=1; input_valid=1; input_token=29;")
    body.append("        repeat (17) begin @(negedge clk); if (!output_valid || output_token !== held_token || input_ready || !busy) $fatal(1,\"overlapping requests disturbed stalled output\"); end")
    body.append("        start_generate=0; input_valid=0;")
    body.append(f"        restart(1, {packed(bos)});")

    rec, ctx, out = projection_names
    projection_tasks = f'''
    task dot_neuron(input integer row,input signed [31:0] expected_recur,input signed [31:0] expected_context);
        begin
            dut.neuron=row; #1;
            if($signed(dut.{rec}) !== expected_recur) $fatal(1,"fixed recurrent dot row=%0d expected=%0d actual=%0d",row,expected_recur,$signed(dut.{rec}));
            if($signed(dut.{ctx}) !== expected_context) $fatal(1,"fixed context dot row=%0d expected=%0d actual=%0d",row,expected_context,$signed(dut.{ctx}));
            dot_checks=dot_checks+2;
        end
    endtask
    task dot_logit(input integer row,input signed [31:0] expected);
        begin
            dut.logit_token=row; #1;
            if($signed(dut.{out}) !== expected) $fatal(1,"fixed output dot row=%0d expected=%0d actual=%0d",row,expected,$signed(dut.{out}));
            dot_checks=dot_checks+1;
        end
    endtask
''' if not (lanes or micro) else lane_tasks
    if lanes or micro:
        decoder_task = f'''
    task decoder_math_case(input [H*7-1:0] context_values,input [4:0] previous,input [5:0] position,input [H*7-1:0] expected,input [4:0] expected_token);
        begin
            math_begin; inject_context(context_values);
            dut.token=previous; dut.reply_count=position; dut.autoregressive=1;
            dut.neuron=0; dut.{'term_index' if micro else 'chunk'}=0; dut.state=dut.INIT; clock_enabled=1;
            wait_output; check_decoder(expected); check_context({'context_values' if conditional else 'expected'});
            if(output_token !== expected_token) $fatal(1,"decoder math argmax token=%0d position=%0d expected=%0d actual=%0d",previous,position,expected_token,output_token);
            decoder_math_checks=decoder_math_checks+H;
            restart(0,{packed(bos)});
        end
    endtask
'''
    else:
        decoder_task = '''
    task decoder_math_case(input [H*7-1:0] context_values,input [4:0] previous,input [5:0] position,input [H*7-1:0] expected,input [4:0] expected_token);
        begin
            wait_idle; inject_context(context_values);
            dut.token=previous; dut.reply_count=position; dut.autoregressive=1;
            for(j=0;j<H;j=j+1) begin
                dut.neuron=j; #1;
                if(dut.activation !== expected[j*7+:7]) $fatal(1,"fixed decoder activation token=%0d position=%0d row=%0d expected=%0d actual=%0d",previous,position,j,$signed(expected[j*7+:7]),$signed(dut.activation));
                decoder_math_checks=decoder_math_checks+1;
            end
            dut.autoregressive=0; #1;
        end
    endtask
'''
    pipeline_monitor=""
    if fast_output:
        assert lanes and not conditional and not micro
        output_counts={row:max(1,math.ceil(len(edges)/lanes)) for row,edges in groups[2].items()}
        fixed_output_chunks=max(output_counts.values())
        chunk_lines=[f"            {row}: expected_output_chunks={count if row_chunks else fixed_output_chunks};"
                     for row,count in output_counts.items()]
        prefix_lines=[]
        for row,edges in groups[2].items():
            prefix_lines.append(f"            {row}: begin expected_output_prefix={lit(64*w['bo'][row])};")
            for edge,(index,coefficient) in enumerate(edges):
                prefix_lines.append(f"                if(completed*{lanes}>{edge}) expected_output_prefix=expected_output_prefix+({lit(coefficient)})*$signed(dut.hidden[{index}]);")
            prefix_lines.append("            end")
        input_counts={row:max(1,math.ceil(len(edges)/lanes)) for row,edges in groups[0].items()}
        fixed_input_chunks=max(input_counts.values())
        input_chunk_lines=[f"            {row}: expected_input_chunks={count if row_chunks else fixed_input_chunks};"
                           for row,count in input_counts.items()]
        embedding_lines=[]
        for token in range(30):
            embedding_lines.append(f"            {token}: begin case(row)")
            embedding_lines.extend(f"                {row}: expected_input_embedding={lit(64*(w['wx'][token][row]+w['bh'][row]))};" for row in range(h))
            embedding_lines.append("                default:begin end endcase end")
        input_prefix_lines=[]
        for row,edges in groups[0].items():
            input_prefix_lines.append(f"            {row}: begin")
            for edge,(index,coefficient) in enumerate(edges):
                input_prefix_lines.append(f"                if(completed*{lanes}>{edge}) expected_input_prefix=expected_input_prefix+({lit(coefficient)})*$signed(dut.hidden[{index}]);")
            input_prefix_lines.append("            end")
        acc_bits=int(re.search(r"ACC_BITS\s*=\s*(\d+)",core_text).group(1))
        minimum_score=-(1<<(acc_bits-1))
        pipeline_monitor=f'''
    integer fused_chunk_checks=0,fused_row_checks=0,fused_output_checks=0;
    integer fused_input_chunks_checked=0,fused_input_rows_checked=0;
    integer input_pipeline_row=0,input_pipeline_chunk=0,input_pipeline_prefix,input_pipeline_base,input_pipeline_final;
    reg input_pipeline_active=0;
    integer pipeline_row=0,pipeline_chunk=0,pipeline_score=0,pipeline_token=0;
    integer pipeline_prefix,pipeline_base,pipeline_final,pipeline_better,pipeline_emitted;
    reg pipeline_active=0;
    function automatic integer expected_output_chunks(input integer row);
        begin
            expected_output_chunks=1;
            case(row)
{chr(10).join(chunk_lines)}
                default:begin end
            endcase
        end
    endfunction
    function automatic signed [31:0] expected_output_prefix(input integer row,input integer completed);
        begin
            expected_output_prefix=0;
            case(row)
{chr(10).join(prefix_lines)}
                default:begin end
            endcase
        end
    endfunction
    function automatic integer expected_input_chunks(input integer row);
        begin expected_input_chunks=1;case(row)
{chr(10).join(input_chunk_lines)}
            default:begin end endcase end
    endfunction
    function automatic signed [31:0] expected_input_embedding(input integer token,input integer row);
        begin expected_input_embedding=0;case(token)
{chr(10).join(embedding_lines)}
            default:begin end endcase end
    endfunction
    function automatic signed [31:0] expected_input_prefix(input integer token,input integer row,input integer completed);
        begin expected_input_prefix=expected_input_embedding(token,row);case(row)
{chr(10).join(input_prefix_lines)}
            default:begin end endcase end
    endfunction
    always @(posedge clk) begin
        if(clock_enabled && rst_n && !clear) begin
            if(dut.state==dut.INIT) begin
                if(!input_pipeline_active)begin input_pipeline_row=0;input_pipeline_chunk=0;input_pipeline_active=1;end
                if(dut.neuron !== input_pipeline_row) $fatal(1,"fast recurrence neuron sequence");
                input_pipeline_base=expected_input_embedding(dut.token,input_pipeline_row);
                #1;
                if(dut.state !== dut.MAC || dut.chunk !== 0 || $signed(dut.accumulator) !== input_pipeline_base)
                    $fatal(1,"fast recurrence INIT did not initialize from embedding");
            end else if(dut.state==dut.MAC) begin
                if(!input_pipeline_active || dut.neuron !== input_pipeline_row || dut.chunk !== input_pipeline_chunk)
                    $fatal(1,"fast recurrence row/chunk sequence");
                input_pipeline_base=expected_input_prefix(dut.token,input_pipeline_row,input_pipeline_chunk);
                input_pipeline_prefix=expected_input_prefix(dut.token,input_pipeline_row,input_pipeline_chunk+1);
                input_pipeline_final=input_pipeline_chunk==expected_input_chunks(input_pipeline_row)-1;
                if($signed(dut.adder_a) !== input_pipeline_base || $signed(dut.accumulated) !== input_pipeline_prefix)
                    $fatal(1,"fast recurrence shared addition prefix");
                fused_input_chunks_checked=fused_input_chunks_checked+1;
                #1;
                if($signed(dut.accumulator) !== input_pipeline_prefix) $fatal(1,"fast recurrence registered prefix");
                if(input_pipeline_final)begin
                    if(dut.state !== dut.ACT) $fatal(1,"fast recurrence ignored its row-specific last chunk");
                    fused_input_rows_checked=fused_input_rows_checked+1;
                    input_pipeline_row=input_pipeline_row+1;input_pipeline_chunk=0;
                    if(input_pipeline_row==H)input_pipeline_active=0;
                end else begin
                    input_pipeline_chunk=input_pipeline_chunk+1;
                    if(dut.state !== dut.MAC || dut.chunk !== input_pipeline_chunk) $fatal(1,"fast recurrence premature row completion");
                end
            end else if(dut.state!=dut.ACT) input_pipeline_active=0;
        end else input_pipeline_active=0;
    end
    // Observe every real fused logit edge. The reference uses direct tensor
    // products, with no dependency on the generator's shared operator code.
    always @(posedge clk) begin
        if(clock_enabled && rst_n && !clear) begin
            if(dut.state==dut.OUT_BIAS || dut.state==dut.OUT_CHECK)
                $fatal(1,"fused output entered an obsolete bias/check state");
            if(dut.state==dut.OUT_MAC) begin
                if(!pipeline_active) begin
                    pipeline_row=0;pipeline_chunk=0;pipeline_score={minimum_score};pipeline_token=0;
                    pipeline_active=1;
                end
                if(dut.logit_token !== pipeline_row || dut.chunk !== pipeline_chunk)
                    $fatal(1,"fused row/chunk sequence expected=%0d/%0d actual=%0d/%0d",pipeline_row,pipeline_chunk,dut.logit_token,dut.chunk);
                if(pipeline_row==27 || pipeline_row==29) $fatal(1,"control token logit was evaluated");
                pipeline_base=expected_output_prefix(pipeline_row,pipeline_chunk);
                pipeline_prefix=expected_output_prefix(pipeline_row,pipeline_chunk+1);
                pipeline_final=pipeline_chunk==expected_output_chunks(pipeline_row)-1;
                if($signed(dut.adder_a) !== pipeline_base || $signed(dut.accumulated) !== pipeline_prefix)
                    $fatal(1,"fused bias/prefix row=%0d chunk=%0d base=%0d prefix=%0d actual_base=%0d actual_prefix=%0d",pipeline_row,pipeline_chunk,pipeline_base,pipeline_prefix,$signed(dut.adder_a),$signed(dut.accumulated));
                if(pipeline_final) begin
                    pipeline_better=pipeline_row==0 || pipeline_prefix>pipeline_score;
                    if(dut.better !== (pipeline_better!=0)) $fatal(1,"fused strict argmax comparison/tie row=%0d",pipeline_row);
                    if(pipeline_better)begin pipeline_score=pipeline_prefix;pipeline_token=pipeline_row;end
                    pipeline_emitted=(dut.reply_count>=63)?28:pipeline_token;
                    fused_row_checks=fused_row_checks+1;
                end
                fused_chunk_checks=fused_chunk_checks+1;
                #1;
                if($signed(dut.accumulator) !== pipeline_prefix || $signed(dut.best_score) !== pipeline_score || dut.best_token !== pipeline_token)
                    $fatal(1,"fused registered prefix/best row=%0d chunk=%0d",pipeline_row,pipeline_chunk);
                if(pipeline_final && pipeline_row==28) begin
                    if(output_valid !== 1 || output_token !== pipeline_emitted || dut.state !== dut.WAIT_OUT)
                        $fatal(1,"fused final chunk was not included in emitted argmax");
                    fused_output_checks=fused_output_checks+1;
                    pipeline_active=0;
                end else begin
                    if(output_valid !== 0 || dut.state !== dut.OUT_MAC) $fatal(1,"premature fused output");
                    if(pipeline_final)begin
                        pipeline_row=(pipeline_row==26)?28:pipeline_row+1;pipeline_chunk=0;
                    end else pipeline_chunk=pipeline_chunk+1;
                    if(dut.logit_token !== pipeline_row || dut.chunk !== pipeline_chunk) $fatal(1,"fused next row/chunk did not restart correctly");
                end
            end else begin pipeline_active=0;end
        end else pipeline_active=0;
    end
'''
    # This independent test expects the exporter to expose these internal
    # observation wires. They are ordinary synthesized datapath wires.
    tb = f'''`timescale 1ns/1ps
module chat_hardwired_tb;
    localparam integer H={h};
    reg clk=0, clock_enabled=1, rst_n=0, clear=0, input_valid=0, start_generate=0, output_ready=0;
    reg [4:0] input_token=0;
    wire input_ready, output_valid, busy;
    wire [4:0] output_token;
    integer cycles=0, dot_checks=0, product_checks=0, hidden_checks=0, token_checks=0, hold_checks=0;
    integer encoder_transactions=0, decoder_math_checks=0, restarts=0, aborts=0, carry_checks=0, shared_operator_checks=0;
    integer j, waits, start_cycle, valid_cycle, accepted_cycle, previous_accept;
    reg [4:0] held_token;
    chat_lm dut(.clk(clk), .rst_n(rst_n), .clear(clear), .input_valid(input_valid),
        .input_token(input_token), .input_ready(input_ready), .start_generate(start_generate),
        .output_valid(output_valid), .output_token(output_token), .output_ready(output_ready), .busy(busy));
    always #5 if(clock_enabled) clk=~clk;
    always @(posedge clk) begin
        cycles=cycles+1;
        if (cycles > 10000000) $fatal(1,"hardwired model timeout");
    end
{pipeline_monitor}
    task wait_idle;
        begin
            waits=0;
            while (!input_ready) begin @(negedge clk); waits=waits+1; if(waits>20000) $fatal(1,"idle timeout"); end
            if (output_valid || busy) $fatal(1,"idle handshake");
        end
    endtask
    task wait_output;
        begin
            waits=0;
            while (!output_valid) begin @(negedge clk); waits=waits+1; if(waits>20000) $fatal(1,"output timeout"); end
            if (input_ready || !busy || output_token>28 || output_token==27) $fatal(1,"valid output handshake/control token");
        end
    endtask
    task check_context(input [H*7-1:0] expected);
        begin
            for(j=0;j<H;j=j+1) begin
                if(dut.hidden[j] !== expected[j*7+:7]) $fatal(1,"context mismatch j=%0d expected=%0d actual=%0d",j,$signed(expected[j*7+:7]),$signed(dut.hidden[j]));
                hidden_checks=hidden_checks+1;
            end
        end
    endtask
    task check_decoder(input [H*7-1:0] expected);
        begin
            for(j=0;j<H;j=j+1) begin
                if(dut.hidden_next[j] !== expected[j*7+:7]) $fatal(1,"decoder mismatch j=%0d expected=%0d actual=%0d",j,$signed(expected[j*7+:7]),$signed(dut.hidden_next[j]));
                hidden_checks=hidden_checks+1;
            end
        end
    endtask
    task inject_context(input [H*7-1:0] values);
        begin for(j=0;j<H;j=j+1) dut.hidden[j]=values[j*7+:7]; #1; end
    endtask
    task inject_decoder(input [H*7-1:0] values);
        begin for(j=0;j<H;j=j+1) dut.hidden_next[j]=values[j*7+:7]; #1; end
    endtask
{projection_tasks}
{product_task}
    task encode_case(input [4:0] value,input [H*7-1:0] expected);
        begin
            wait_idle; @(negedge clk); input_token=value; input_valid=1; start_cycle=cycles;
            @(negedge clk); input_valid=0;
            wait_idle; check_context(expected);
            encoder_transactions=encoder_transactions+1;
            if(encoder_transactions<5) $display("ENCODER_CYCLES %0d",cycles-start_cycle);
        end
    endtask
{decoder_task}
    task restart(input integer asynchronous,input [H*7-1:0] bos_context);
        begin
            @(negedge clk); input_valid=0; start_generate=0; output_ready=0;
            if(asynchronous) begin
                #2; rst_n=0; #1;
                if(output_valid !== 0 || output_token !== 0 || busy !== 1 || input_ready !== 0) $fatal(1,"asynchronous reset outputs did not change without a clock");
                for(j=0;j<H;j=j+1) if(dut.hidden[j] !== 0) $fatal(1,"asynchronous context reset");
                #1; rst_n=1;
            end else begin clear=1; @(negedge clk); clear=0; end
            wait_idle; check_context(bos_context); restarts=restarts+1;
        end
    endtask
    task begin_generation(input integer sample);
        begin
            wait_idle; @(negedge clk); start_generate=1; start_cycle=cycles; previous_accept=-1;
            @(negedge clk); start_generate=0;
        end
    endtask
    task accept_token(input [4:0] expected,input [H*7-1:0] decoder_expected,input integer position,input integer sample);
        integer stall, visible;
        begin
            wait_output; valid_cycle=cycles;
            if(output_token !== expected) $fatal(1,"token mismatch sample=%0d position=%0d expected=%0d actual=%0d",sample,position,expected,output_token);
            check_decoder(decoder_expected); held_token=output_token;
            stall=(position+sample+31)%13;
            for(visible=0;visible<stall;visible=visible+1) begin
                @(negedge clk);
                if(output_valid !== 1 || output_token !== held_token || input_ready || !busy) $fatal(1,"unstable output backpressure");
                hold_checks=hold_checks+1;
            end
            output_ready=1; @(negedge clk); output_ready=0; accepted_cycle=cycles;
            if(sample>=0 && sample<5) $display("OUTPUT_CYCLES %0d %0d %0d %0d %0d %0d",sample,position,expected,valid_cycle-start_cycle,previous_accept<0?-1:valid_cycle-previous_accept,stall);
            previous_accept=accepted_cycle; token_checks=token_checks+1;
        end
    endtask
    task finish_generation;
        begin if(!input_ready || busy || output_valid) $fatal(1,"EOS did not complete generation"); end
    endtask
    task abort_case(input integer offset,input integer asynchronous,input [H*7-1:0] bos_context);
        begin
            restart(0,bos_context); @(negedge clk); start_generate=1;
            @(negedge clk); start_generate=0;
            repeat(offset) @(negedge clk);
            restart(asynchronous,bos_context); aborts=aborts+1;
        end
    endtask
    initial begin
        repeat(2) @(negedge clk); rst_n=1;
        wait_idle;
{chr(10).join(body)}
        $display("PASS hardwired independent_integer dot_checks=%0d product_checks=%0d hidden_checks=%0d decoder_math_checks=%0d token_checks=%0d hold_checks=%0d encoder_transactions=%0d restarts=%0d aborts=%0d carry_checks=%0d shared_operator_checks=%0d cycles=%0d",dot_checks,product_checks,hidden_checks,decoder_math_checks,token_checks,hold_checks,encoder_transactions,restarts,aborts,carry_checks,shared_operator_checks,cycles);
        {('$display("FUSED_METRICS fused_chunk_checks=%0d fused_row_checks=%0d fused_output_checks=%0d fused_input_chunks_checked=%0d fused_input_rows_checked=%0d",fused_chunk_checks,fused_row_checks,fused_output_checks,fused_input_chunks_checked,fused_input_rows_checked);' if fast_output else '')}
        $finish;
    end
endmodule
'''
    path = output / "chat_hardwired_tb.v"
    path.write_text(tb)
    return path, arithmetic, prompt_reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--core", required=True, type=Path)
    parser.add_argument("--iverilog-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--random-vectors", type=int, default=160)
    parser.add_argument("--random-prompts", type=int, default=48)
    parser.add_argument("--projection-names", nargs=3, default=["recur_sum", "context_sum", "output_sum"])
    parser.add_argument("--lanes",type=int,choices=(1,2,4,8),help="verify the shared fixed-edge lane architecture")
    parser.add_argument("--micro",action="store_true",help="verify serial fixed-CSD microterms and explicit add/sub carrychain")
    parser.add_argument("--residual-init-folded",action="store_true",help="verify identity diagonal moved from MAC into the shared INIT adder")
    parser.add_argument("--fast-output",action="store_true",help="prove fused output bias/final-chunk argmax for shared operator lanes")
    parser.add_argument("--row-chunks",action="store_true",help="use independent per-row nonzero chunk deadlines for fast output")
    parser.add_argument("--factor-embedding",action="store_true",help="check factored Wx/Bh signals and every valid/default address")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    weights_path, core_path = args.weights.resolve(), args.core.resolve()
    tool_root, output = args.iverilog_root.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    protected = [weights_path, core_path, Path(__file__).resolve()]
    before = {str(path): digest(path) for path in protected}
    weights = json.loads(weights_path.read_text())
    assert not(args.micro and args.lanes)
    assert not args.fast_output or (args.lanes and not args.micro)
    assert not(args.row_chunks or args.factor_embedding) or args.fast_output
    if args.fast_output:
        assert weights.get("decoder")!="conditional_previous_character_and_reply_position"
    assert not args.residual_init_folded or args.micro
    if args.residual_init_folded:
        assert weights.get("decoder")!="conditional_previous_character_and_reply_position"
        assert weights.get("fixed_residual_diagonal")==1<<weights["weight_fraction_bits"]
        assert all(weights["wh"][index][index]==weights["fixed_residual_diagonal"] for index in range(weights["hidden"]))
    h = validate_weights(weights,args.micro or bool(args.lanes))
    bounds = micro_bounds(weights,core_path.read_text(),args.residual_init_folded) if args.micro else arithmetic_bounds(weights,core_path.read_text())
    rng = random.Random(0x351616)
    vectors = [[0]*h, [-64]*h, [63]*h,
               [63 if j%2 else -64 for j in range(h)],
               [-64 if j%2 else 63 for j in range(h)]]
    for j in range(h):
        for value in (-64, 63):
            vector = [0]*h
            vector[j] = value
            vectors.append(vector)
    vectors.extend([[rng.randrange(-64,64) for _ in range(h)] for _ in range(args.random_vectors)])
    if args.lanes:
        # Shared operator implementations may have no coefficient-specific
        # product wires. Uniform vectors exercise every routed signed product
        # at all 128 Q6 values, including triple and negation boundary cases.
        vectors.extend([[value]*h for value in range(-64,64)])
    prompts = ["hi", "hello", "bye", "thanks", "how are you", "", "a", " ", "z", "what is your name"]
    prompts.extend("".join(rng.choice(ALPHABET) for _ in range(rng.randrange(1,20))) for _ in range(args.random_prompts))
    tb, arithmetic, prompt_reports = make_tb(weights, vectors, prompts, output, args.projection_names,core_path.read_text(),args.lanes,args.micro,args.residual_init_folded,args.fast_output,args.row_chunks,args.factor_embedding)
    ivl = next((candidate for candidate in (tool_root/"lib/x86_64-linux-gnu/ivl",tool_root/"lib/ivl") if candidate.is_dir()),None)
    assert ivl is not None, "Icarus library missing"
    executable = output / "hardwired.vvp"
    compile_command = [str(tool_root/"bin/iverilog"), "-B",str(ivl), "-g2012", "-s","chat_hardwired_tb", "-o",str(executable),str(core_path),str(tb)]
    started=time.monotonic()
    compiled=subprocess.run(compile_command,text=True,capture_output=True,timeout=args.timeout)
    (output/"compile.log").write_text(compiled.stdout+compiled.stderr)
    if compiled.returncode:
        raise RuntimeError(compiled.stderr)
    completed=subprocess.run([str(tool_root/"bin/vvp"),str(executable)],text=True,capture_output=True,timeout=args.timeout)
    log=completed.stdout+completed.stderr
    (output/"rtl.log").write_text(log)
    if completed.returncode or "PASS hardwired independent_integer" not in log:
        raise RuntimeError(log[-10000:])
    after={str(path):digest(path) for path in protected}
    assert before==after,"sources changed while verifying hardware"
    counts = dict((name,int(value)) for name,value in re.findall(r"(\w+)=(\d+)",log.split("PASS hardwired independent_integer")[-1]))
    timing=[]
    for line in log.splitlines():
        if line.startswith("OUTPUT_CYCLES "):
            sample,position,token,start_to_valid,accept_to_valid,stall=map(int,line.split()[1:])
            timing.append({"sample":sample,"position":position,"token":token,"generate_to_valid_cycles":start_to_valid,
                           "previous_accept_to_valid_cycles":accept_to_valid,"backpressure_cycles":stall})
    expected_schedule=None
    if args.fast_output:
        input_counts={row:max(1,math.ceil(sum(weights['wh'][source][row]!=0 for source in range(h))/args.lanes)) for row in range(h)}
        output_counts={row:max(1,math.ceil(sum(weights['wo'][source][row]!=0 for source in range(h))/args.lanes)) for row in list(range(27))+[EOS]}
        input_compute=(sum(count+2 for count in input_counts.values()) if args.row_chunks else h*(max(input_counts.values())+2))+1
        output_compute=sum(output_counts.values()) if args.row_chunks else 28*max(output_counts.values())
        expected_schedule={'input_compute_cycles':input_compute,'input_token_cycles':input_compute+1,
                           'first_output_valid_cycles':output_compute+1,
                           'subsequent_output_token_interval_cycles':input_compute+output_compute+1,
                           'input_chunks_by_row':input_counts,'output_chunks_by_row':output_counts}
        assert all(int(value)==input_compute+1 for value in re.findall(r"ENCODER_CYCLES (\d+)",log))
        assert all(row['generate_to_valid_cycles']==output_compute+1 for row in timing if row['position']==0)
        assert all(row['previous_accept_to_valid_cycles']==input_compute+output_compute for row in timing if row['position']>0)
    summary={"passed":True,"independent_specification": "direct signed integer tensor dots; ties rounded toward positive infinity; saturation [-64,63]",
             "hidden":h,"weight_bits":weights["weight_bits"],"weight_fraction_bits":weights["weight_fraction_bits"],"hidden_scale":64,"fixed_edge_lanes":args.lanes,"serial_csd_microterms":args.micro,
             "residual_initializer_folded":args.residual_init_folded,
             "fused_output":args.fast_output,"variable_row_chunks":args.row_chunks,"factored_embedding":args.factor_embedding,
             "independent_expected_schedule":expected_schedule,
             "exhaustive_routed_q6_values":list(range(-64,64)) if args.lanes or args.micro else None,
             "conditional_decoder":weights.get("decoder")=="conditional_previous_character_and_reply_position",
             "vectors":len(vectors),"encoder_token_coverage":list(range(30)),
             "decoder_previous_token_coverage":list(range(30)),"decoder_position_coverage":list(range(64)),
             "arithmetic_coverage":arithmetic,"arithmetic_bounds":bounds,"counts":counts,"generation_samples":prompt_reports,"timing":timing,
             "forced_deadline_generations":sum(row["forced_eos"] for row in prompt_reports),
             "maximum_visible_tokens_checked":max(len(row["tokens"])-1 for row in prompt_reports),
             "encoder_cycle_observations":[int(x) for x in re.findall(r"ENCODER_CYCLES (\d+)",log)],
             "seconds":round(time.monotonic()-started,3),"sources_sha256":after,
             "testbench_sha256":digest(tb),"rtl_log_sha256":digest(output/"rtl.log"),
             "cgroup":Path("/proc/self/cgroup").read_text().strip()}
    (output/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({"passed":True,"counts":counts,"arithmetic_coverage":arithmetic,"timing":timing[:3]},indent=2))


if __name__=="__main__":
    main()
