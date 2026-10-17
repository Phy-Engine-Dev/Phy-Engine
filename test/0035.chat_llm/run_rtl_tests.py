#!/usr/bin/env python3
"""Run independent chat RTL tests and build a sparse physical-replay oracle.

This script needs Icarus only.  It does not run host inference on behalf of
the circuit: exact integer inference is solely the independent test oracle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--iverilog-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", default=600, type=int)
    args = parser.parse_args()
    repo, output, tool_root = args.repo.resolve(), args.output.resolve(), args.iverilog_root.resolve()
    source = repo / "test/0035.chat_llm"
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(source))
    from train_model import integer_reply
    from byte_terminal_reference import TerminalReference

    weights = json.loads((source / "model/weights.json").read_text())
    turns = []
    for prompt in ("hi", "hello", "bye", "hi"):
        reply = integer_reply(weights, prompt)
        assert reply["terminated"] and reply["text"], "integer model must produce a finite learned reply"
        turns.append({"prompt": prompt, "reply": reply["text"], "tokens": reply["tokens"]})
    fixture = "\n".join(
        f'        do_turn("{turn["prompt"]}","{turn["reply"]}","turn_{i}_{turn["prompt"]}");'
        for i, turn in enumerate(turns)
    ) + "\n"
    (output / "chat_top_vectors.vh").write_text(fixture)

    protected = [*source.glob("*.v"),
                 *(source / name for name in ("run_rtl_tests.py", "train_model.py", "byte_terminal_reference.py")),
                 *source.glob("model/*.v"), *source.glob("model/*.vh"),
                 *source.glob("model/*.json"), source / "model/corpus.tsv"]
    hashes_before = {str(path.relative_to(repo)): sha256(path) for path in sorted(set(protected))}
    (output / "source-before.sha256.json").write_text(json.dumps(hashes_before, indent=2) + "\n")
    ivl = next((candidate for candidate in (tool_root / "lib/x86_64-linux-gnu/ivl", tool_root / "lib/ivl") if candidate.is_dir()), None)
    if ivl is None:
        raise RuntimeError("Icarus root has no ivl library directory")
    tests = [
        ("byte_input", "chat_byte_input_tb", ["chat_byte_input.v", "chat_byte_input_tb.v"]),
        ("model", "chat_lm_tb", ["model/weights.v", "chat_lm.v", "chat_lm_tb.v"]),
        ("terminal", "chat_byte_terminal_tb", ["chat_byte_terminal.v", "chat_byte_terminal_tb.v"]),
        ("top", "chat_top_tb", ["chat_top.v", "chat_top_tb.v"]),
    ]
    reports = []
    for name, top, sources in tests:
        executable = output / (name + ".vvp")
        compile_command = [str(tool_root / "bin/iverilog"), "-B", str(ivl), "-g2012", "-s", top,
                           "-I", str(source), "-I", str(output), "-o", str(executable),
                           *(str(source / entry) for entry in sources)]
        started = time.monotonic()
        compiled = subprocess.run(compile_command, cwd=source, text=True, capture_output=True, timeout=args.timeout)
        (output / (name + "-compile.log")).write_text(compiled.stdout + compiled.stderr)
        if compiled.returncode:
            raise RuntimeError(f"{name} compilation failed: {compiled.stderr}")
        command = [str(tool_root / "bin/vvp"), str(executable)]
        if name == "top":
            command.append("+ORACLE=" + str(output / "chat-oracle.jsonl"))
        completed = subprocess.run(command, cwd=source, text=True, capture_output=True, timeout=args.timeout)
        log = completed.stdout + completed.stderr
        log_path = output / (name + ".log")
        log_path.write_text(log)
        if completed.returncode or "PASS" not in log:
            raise RuntimeError(f"{name} RTL test failed: {log}")
        reports.append({"name": name, "passed": True, "seconds": round(time.monotonic() - started, 3),
                        "log_sha256": sha256(log_path), "vvp_sha256": sha256(executable)})
        print(f"Chat {name} RTL PASS", flush=True)

    # Reconstruct character history from public terminal handshakes and compare
    # all ASCII byte cells to the independent line-list specification at every checkpoint.
    terminal = TerminalReference()
    state = {"clk": 0, "rst_n": 0, "scroll_up": 0, "scroll_down": 0}
    stream, reply_stream, snapshots = [], [], []
    phases, known_control_bits = 0, 0
    sampled_up = sampled_down = 0
    for line in (output / "chat-oracle.jsonl").open():
        record = json.loads(line)
        previous = state.copy()
        state.update(record["inputs"])
        outputs = record["outputs"]
        known_control_bits += sum(8 if name == "tx_char" else 1 for name in outputs)
        if state["rst_n"] and state["clk"] and not previous["clk"]:
            if state["scroll_up"] and not sampled_up:
                terminal.scroll(1)
            elif state["scroll_down"] and not sampled_down:
                terminal.scroll(-1)
            sampled_up, sampled_down = state["scroll_up"], state["scroll_down"]
            if outputs.get("tx_valid"):
                character = outputs["tx_char"]
                terminal.accept(character)
                stream.append(character)
                if outputs["tx_reply"]:
                    reply_stream.append(character)
        if "display_hex" in record:
            expected = f"{terminal.display_integer():0{len(terminal.visible_bytes())*2}x}"
            if record["display_hex"].lower() != expected:
                raise AssertionError(f'independent terminal ASCII bytes differ at {record["stage"]}')
            assert record["terminal_bytes"] == len(stream)
            snapshots.append({"stage": record["stage"], "phase": phases, "terminal_bytes": len(stream),
                              "history_lines": len(terminal.lines), "view_offset": terminal.offset,
                              "total_lines_created": terminal.lines_created,
                              "display_sha256": hashlib.sha256(terminal.visible_bytes()).hexdigest(),
                              "display_hex": expected})
        phases += 1
    expected_stream = "u " + "".join(turn["prompt"] + "\na " + turn["reply"] + "\nu " for turn in turns)
    expected_replies = "".join(turn["reply"] for turn in turns)
    assert bytes(stream).decode("ascii") == expected_stream, "public input/reply character stream differs"
    assert bytes(reply_stream).decode("ascii") == expected_replies, "public learned replies differ"
    assert terminal.lines_created >= 9, "automatic screen scrolling was not exercised"
    assert any(snapshot["view_offset"] > 0 for snapshot in snapshots), "manual upward scrolling was not exercised"
    assert terminal.offset == 0, "manual downward scrolling did not return to the live tail"
    hashes_after = {str(path.relative_to(repo)): sha256(path) for path in sorted(set(protected))}
    (output / "source-after.sha256.json").write_text(json.dumps(hashes_after, indent=2) + "\n")
    changed = [name for name in hashes_before if hashes_before[name] != hashes_after[name]]
    assert not changed, "chat source changed while producing the oracle: " + ", ".join(changed)
    summary = {"passed": True, "tests": reports, "learned_turns": turns,
               "oracle_sha256": sha256(output / "chat-oracle.jsonl"), "oracle_phases": phases,
               "defined_control_bit_checks": known_control_bits, "terminal_bytes": len(stream),
               "learned_reply_bytes": len(reply_stream), "ascii_display_snapshots": len(snapshots),
               "independent_ascii_byte_checks": len(snapshots) * len(terminal.visible_bytes()),
               "defined_display_bit_checks": len(snapshots) * len(terminal.visible_bytes()) * 8,
               "geometry": {"columns": terminal.columns,"visible_lines": terminal.visible_count,
                            "history_lines": terminal.capacity,"display_cells": len(terminal.visible_bytes())},
               "snapshots": snapshots,
               "terminal_stream": expected_stream, "neural_output_stream": expected_replies,
               "sources_sha256": hashes_after, "cgroup": Path("/proc/self/cgroup").read_text().strip()}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (output / "chat-oracle-metadata.json").write_text(json.dumps({key: value for key, value in summary.items() if key not in ("snapshots", "tests")}, indent=2) + "\n")
    print(f"Chat independent RTL oracle PASS: {phases} phases, {len(snapshots)*len(terminal.visible_bytes())} ASCII byte checks", flush=True)


if __name__ == "__main__":
    main()
