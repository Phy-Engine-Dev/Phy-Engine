#!/usr/bin/env python3
"""Verify actual CPU SAV exports and runtime independence of embedded Yosys.

Run inside the Linux test cgroup. This is an export/area acceptance test;
CPU instruction semantics are tested by the independent RTL and PE runners.
"""

import argparse
from collections import Counter
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


PIN_COUNTS = {
    "Logic Input": 1, "Logic Output": 1, "No Gate": 2, "Yes Gate": 2,
    "And Gate": 3, "Or Gate": 3, "Nand Gate": 3, "Nor Gate": 3,
    "Xor Gate": 3, "Xnor Gate": 3, "Imp Gate": 3, "Nimp Gate": 3,
    "Half Adder": 4, "Full Adder": 5, "D Flipflop": 4, "JK Flipflop": 5,
    "Half Subtractor": 4, "Full Subtractor": 5,
    "8bit Input": 8, "Eight Bit Display": 8, "8bit Display": 8,
}


def inspect_save(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    status = document["Experiment"]["StatusSave"]
    if isinstance(status, str):
        status = json.loads(status)
    elements = status["Elements"]
    by_id = {element["Identifier"]: element for element in elements}
    assert len(by_id) == len(elements), "duplicate element identifiers"
    histogram = Counter(element["ModelID"] for element in elements)
    assert set(histogram) <= PIN_COUNTS.keys(), f"unexpected physical models: {histogram}"
    for wire in status["Wires"]:
        for endpoint in ("Source", "Target"):
            assert wire[endpoint] in by_id, "wire refers to a missing element"
            element = by_id[wire[endpoint]]
            assert 0 <= wire[endpoint + "Pin"] < PIN_COUNTS[element["ModelID"]], "invalid physical pin"
    assert histogram["Eight Bit Display"] + histogram["8bit Display"] > 0, "bus outputs were not packed"
    return {"elements": len(elements), "wires": len(status["Wires"]), "models": dict(sorted(histogram.items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=5000)
    args = parser.parse_args()
    binary, repo, output = args.binary.resolve(), args.repo.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = {
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "cgroup": Path("/proc/self/cgroup").read_text().strip(),
        "area_limit": args.limit, "exports": [],
    }
    cases = [
        ("rv32i_top", "test/0034.riscv_compact/rv32i_top.v"),
        ("rv32i_core", "test/0034.riscv_compact/rv32i_top.v"),
        ("x8086_top", "test/0033.8086_subset/x8086_top.v"),
        ("x8086_core", "test/0033.8086_subset/x8086_top.v"),
    ]
    failures = []
    with tempfile.TemporaryDirectory(prefix="phy-engine-standalone-") as temporary:
        isolated = Path(temporary)
        executable = isolated / "verilog2plsav"
        shutil.copy2(binary, executable)
        environment = os.environ.copy()
        environment["PATH"] = "/nonexistent-no-external-synthesis"
        source_check = isolated / "frontend-check.v"
        source_check.write_text("module top(input a, input b, output y); assign y=a^b; endmodule\n")
        # Check the retained native frontend and reject its tuning flags on the
        # default Yosys path instead of silently ignoring them.
        help_result = subprocess.run([str(executable), "--help"], cwd=isolated, env=environment,
                                     text=True, capture_output=True, timeout=30)
        assert help_result.returncode == 0, "--help failed"
        native_save = isolated / "native.sav"
        native_result = subprocess.run([str(executable), str(native_save), str(source_check),
                                        "--frontend", "native", "-O0", "--strict-export"],
                                       cwd=isolated, env=environment, text=True, capture_output=True, timeout=30)
        assert native_result.returncode == 0 and native_save.exists(), "retained native frontend failed"
        for options in (["-O0"], ["--no-assume-binary-inputs"], ["--opt-timeout-ms", "100"]):
            rejected_save = isolated / "rejected.sav"
            rejected = subprocess.run([str(executable), str(rejected_save), str(source_check), *options],
                                      cwd=isolated, env=environment, text=True, capture_output=True, timeout=30)
            assert rejected.returncode != 0 and not rejected_save.exists(), f"unsupported frontend options accepted: {options}"
        # Input HDL/includes remain accessible; executable and mapping resources
        # must be sufficient without Yosys or ABC programs on PATH.
        for top, source in cases:
            for level in range(1, 5):
                name = f"{top}-O{level}"
                save = output / (name + ".sav")
                started = time.monotonic()
                completed = subprocess.run(
                    [str(executable), str(save), str(repo / source), "--top", top,
                     f"-O{level}", "--strict-export", "--report"],
                    cwd=isolated, env=environment, text=True, capture_output=True, timeout=180,
                )
                (output / (name + ".log")).write_text(completed.stderr + completed.stdout, encoding="utf-8")
                record = {"top": top, "level": level, "seconds": round(time.monotonic() - started, 3),
                          "returncode": completed.returncode}
                try:
                    assert completed.returncode == 0, f"converter failed: {name}"
                    layout = re.search(r"\blayout=.*?\bskipped=(\d+)", completed.stderr)
                    assert layout and layout.group(1) == "0", f"layout left unplaced elements: {name}"
                    record.update(inspect_save(save))
                    if top.endswith("_core"):
                        assert record["models"].get("8bit Input", 0) > 0, "external byte bus was not packed"
                    if level == 4:
                        assert record["elements"] <= args.limit, f"{name}: {record['elements']} exceeds {args.limit}"
                except (AssertionError, KeyError, ValueError) as error:
                    record["error"] = str(error)
                    failures.append(str(error))
                result["exports"].append(record)
                print(json.dumps(record), flush=True)
    result["passed"] = not failures
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
