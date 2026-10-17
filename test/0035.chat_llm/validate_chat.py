#!/usr/bin/env python3
"""Replay independent RTL stimuli through saved chat and its physical byte displays."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from byte_terminal_reference import TerminalReference


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def display_integer(terminal):
    values = [ord(character) if isinstance(character, str) else character
              for line in terminal.visible_lines() for character in line]
    assert 0 < len(values) <= 80 and all(0 <= value < 256 for value in values)
    return sum(value << (8 * cell) for cell, value in enumerate(values))


def decode_display(display_hex, columns=8, rows=4):
    value = int(display_hex, 16)
    return [[(value >> (8 * (row * columns + column))) & 255 for column in range(columns)] for row in range(rows)]


def check_behavioral_screen(oracle, columns=8, rows=4, history_lines=8):
    terminal = TerminalReference(history_lines=history_lines, columns=columns, visible_lines=rows)
    last_clock = 0
    last_scroll_up = last_scroll_down = 0
    previous_busy = 1
    input_state = {"clk": 0, "rst_n": 0, "scroll_up": 0, "scroll_down": 0}
    phases = display_bits = snapshots = accepted = 0
    turn_stream = []
    for line in oracle.read_text().splitlines():
        if not line:
            continue
        record = json.loads(line)
        if "metadata" in record:
            continue
        input_state.update(record["inputs"])
        inputs, outputs = input_state, record["outputs"]
        clock = inputs.get("clk", 0)
        if not inputs.get("rst_n", 0):
            terminal = TerminalReference(history_lines=history_lines, columns=columns, visible_lines=rows)
            last_scroll_up = last_scroll_down = 0
        elif clock and not last_clock:
            # tx_valid is an actual terminal acceptance pulse, including prompt
            # echo and neural output. The reference knows character history only.
            if outputs.get("tx_valid", 0):
                byte = outputs["tx_char"]
                terminal.accept(byte)
                accepted += 1
                if outputs.get("tx_reply", 1):
                    turn_stream.append(chr(byte))
            up, down = inputs.get("scroll_up", 0), inputs.get("scroll_down", 0)
            if not previous_busy and up and not last_scroll_up:
                terminal.scroll(1)
            elif not previous_busy and down and not last_scroll_down:
                terminal.scroll(-1)
            last_scroll_up, last_scroll_down = up, down
        if "display_hex" in record:
            expected = f"{display_integer(terminal):0{columns*rows*2}x}"
            actual = record["display_hex"].lower()
            if expected != actual:
                raise AssertionError(f"phase {phases} ({record.get('stage', '')}): RTL bytes differ from independent character-history reference")
            if "terminal_bytes" in record:
                assert record["terminal_bytes"] == accepted, "terminal acceptance count differs from reference"
            snapshots += 1
            display_bits += columns*rows*8
        previous_busy = outputs.get("busy", previous_busy)
        last_clock = clock
        phases += 1
    assert snapshots and accepted, "oracle must include accepted terminal characters and complete screen snapshots"
    return {"passed": True, "compared_phases": phases, "reference_display_bit_checks": display_bits,
            "reference_snapshots": snapshots, "terminal_characters": accepted,
            "neural_output_stream": "".join(turn_stream)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner", required=True, type=Path)
    parser.add_argument("--oracle", required=True, type=Path)
    parser.add_argument("--saves", nargs="+", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--rtl-summary", type=Path)
    parser.add_argument("--limit", type=int, default=10000)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--rows", type=int, default=4)
    parser.add_argument("--history-lines", type=int, default=8)
    args = parser.parse_args()
    runner, oracle, output = args.runner.resolve(), args.oracle.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    frozen = {str(path.resolve()): sha256(path) for path in (runner, oracle, *args.saves)}
    result = {"runner_sha256": frozen[str(runner)], "oracle_sha256": frozen[str(oracle)],
              "cgroup": Path("/proc/self/cgroup").read_text().strip(), "clock_input_only": True,
              "behavioral_screen": check_behavioral_screen(oracle, args.columns, args.rows, args.history_lines),
              "display_columns": args.columns, "display_rows": args.rows, "history_lines": args.history_lines,
              "saved_hardware": []}
    if args.rtl_summary:
        result["independent_rtl_summary"] = json.loads(args.rtl_summary.read_text())
        result["independent_rtl_summary_sha256"] = sha256(args.rtl_summary)
    for save in args.saves:
        save = save.resolve()
        document = json.loads(save.read_text())
        status = document["Experiment"]["StatusSave"]
        status = json.loads(status) if isinstance(status, str) else status
        assert len(status["Elements"]) <= args.limit, f"complete SAV exceeds the {args.limit} component limit"
        name = save.stem
        report = output / (name + "-saved-report.json")
        started = time.monotonic()
        with (output / (name + "-saved.log")).open("w") as log:
            completed = subprocess.run([str(runner), str(save), str(oracle), str(report)],
                                       stdout=log, stderr=subprocess.STDOUT, text=True,
                                       timeout=args.timeout, env=os.environ.copy())
        assert completed.returncode == 0, f"saved chat hardware failed; see {name}-saved.log"
        validation = json.loads(report.read_text())
        assert validation["passed"]
        assert validation["compared_phases"] == result["behavioral_screen"]["compared_phases"], "physical replay did not consume every oracle phase"
        assert validation["display_snapshots"] == result["behavioral_screen"]["reference_snapshots"], "physical replay omitted display snapshots"
        assert validation["physical_display_bit_checks"] == result["behavioral_screen"]["reference_display_bit_checks"], "physical replay omitted defined display bits"
        assert validation["neural_output_stream"] == result["behavioral_screen"]["neural_output_stream"], "neural saved output differs from RTL stream"
        validation["save"] = str(save)
        validation["save_sha256"] = sha256(save)
        validation["seconds"] = round(time.monotonic() - started, 3)
        for snapshot in validation["snapshots"]:
            snapshot["byte_rows"] = decode_display(snapshot["display_hex"], args.columns, args.rows)
            # This is a report of captured bytes, not a circuit glyph renderer.
            snapshot["ascii_rows"] = ["".join(chr(value) for value in row) for row in snapshot["byte_rows"]]
        result["saved_hardware"].append(validation)
        print(json.dumps({key: value for key, value in validation.items() if key != "snapshots"}), flush=True)
    assert frozen == {path: sha256(Path(path)) for path in frozen}, "runner, oracle or SAV changed during acceptance"
    result["frozen_artifacts"] = frozen
    result["passed"] = True
    (output / "chat-acceptance-summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
