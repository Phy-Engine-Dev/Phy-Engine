#!/usr/bin/env python3
"""Measure user-visible dialogue latency from the settled RTL/SAV oracle.

No neural computation is performed here. The supplied oracle must already
pass independent RTL and actual SAV replay before its numbers are released.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", required=True, type=Path)
    parser.add_argument("--rtl-summary", required=True, type=Path)
    parser.add_argument("--core-proof", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--clock-hz", type=int, default=20000)
    args = parser.parse_args()
    rtl = json.loads(args.rtl_summary.read_text())
    proof = json.loads(args.core_proof.read_text())
    assert rtl["passed"] and proof["passed"]
    assert rtl["oracle_sha256"] == sha(args.oracle)
    encoder_cycles = proof["encoder_cycle_observations"]
    assert len(set(encoder_cycles)) == 1
    first = [row["generate_to_valid_cycles"] for row in proof["timing"] if row["position"] == 0]
    subsequent = [row["previous_accept_to_valid_cycles"] + 1 for row in proof["timing"] if row["position"] > 0]
    assert first and subsequent and len(set(first))==1 and len(set(subsequent))==1
    first_output_cycles=first[0]
    per_token=subsequent[0]
    state = {"clk": 0, "rst_n": 0, "char_commit": 0, "char_in": 0}
    sampled_commit = 0
    cycles = 0
    pending = None
    turns = []
    for line in args.oracle.open():
        record = json.loads(line)
        previous = dict(state)
        state.update(record["inputs"])
        if not (state["clk"] and not previous["clk"]):
            continue
        cycles += 1
        if not state["rst_n"]:
            sampled_commit = 0
            continue
        output = record["outputs"]
        if state["char_commit"] and not sampled_commit and state["char_in"] in (10,13):
            assert pending is None
            turn = rtl["learned_turns"][len(turns)]
            pending = {"prompt": turn["prompt"], "reply": turn["reply"], "commit": cycles, "reply_accepts": [], "prefix_stage":0}
        sampled_commit = state["char_commit"]
        if pending is None:
            continue
        if output.get("tx_valid") and output.get("tx_reply"):
            pending["reply_accepts"].append(cycles)
        if output.get("tx_valid") and not output.get("tx_reply"):
            char=output["tx_char"]
            stage=pending["prefix_stage"]
            if stage==0 and char==10:
                pending["prefix_stage"]=1
            elif stage==1 and char==97:
                pending["prefix_stage"]=2
            elif stage==2 and char==32:
                pending["prefix_stage"]=3
            elif stage==3 and char==10:
                pending["newline"]=cycles
                pending["prefix_stage"]=4
        if pending.get("newline") and output.get("busy") == 0:
            assert len(pending["reply_accepts"]) == len(pending["reply"])
            start = pending["commit"]
            elapsed = cycles-start
            turns.append({"prompt": pending["prompt"], "reply": pending["reply"],
                          "visible_characters": len(pending["reply"]),
                          "commit_to_first_character_cycles": pending["reply_accepts"][0]-start if pending["reply_accepts"] else None,
                          "commit_to_last_character_acceptance_cycles": pending["reply_accepts"][-1]-start if pending["reply_accepts"] else None,
                          "commit_to_eos_acceptance_cycles": pending["newline"]-1-start,
                          "commit_to_reply_newline_acceptance_cycles": pending["newline"]-start,
                          "commit_to_next_turn_ready_cycles": elapsed,
                          "nominal_next_turn_ready_seconds": elapsed/args.clock_hz,
                          "accepted_character_intervals": [b-a for a,b in zip(pending["reply_accepts"],pending["reply_accepts"][1:])]})
            pending = None
    assert pending is None and len(turns) == len(rtl["learned_turns"])
    summary = {"passed": True, "oracle_sha256": sha(args.oracle),
               "rtl_summary_sha256": sha(args.rtl_summary), "core_proof_sha256": sha(args.core_proof),
               "measured_clock_edges": cycles, "configured_clock_hz": args.clock_hz,
               "input_token_cycles": encoder_cycles[0], "output_token_cycles": per_token,
               "first_output_valid_cycles": first_output_cycles,
               "old_serial_output_token_cycles": 906,
               "output_cycle_speedup": 906/per_token,
               "full_reply_core_formula": f"{first_output_cycles}+{per_token}*visible_characters+1 to EOS acceptance, with continuously ready downstream; includes EOS, excludes prompt, terminal and controller",
               "max_visible_characters": 63, "max_reply_core_cycles": first_output_cycles+per_token*63+1,
               "max_reply_core_nominal_seconds": (first_output_cycles+per_token*63+1)/args.clock_hz,
               "timing_scope": "Nominal simulation-clock time. The commit measurement includes outstanding FIFO work, prompt processing, display redraw, and next-turn initialization. PhysicsLab wall time depends on simulator speed.",
               "eos_measurement": "The public reply newline is accepted one clock after the top controller accepts EOS. EOS column is newline cycle minus one, following the unchanged REPLY-to-NEWLINE control path.",
               "measured_turns": turns}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
