#!/usr/bin/env python3
"""Export a self-contained neural chat circuit with genuine physical byte displays."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time
import uuid

from linux_resource import require_shared16


PIN_COUNTS = {
    "Logic Input": 1, "Logic Output": 1, "No Gate": 2, "Yes Gate": 2,
    "And Gate": 3, "Or Gate": 3, "Nand Gate": 3, "Nor Gate": 3,
    "Xor Gate": 3, "Xnor Gate": 3, "Imp Gate": 3, "Nimp Gate": 3,
    "Half Adder": 4, "Full Adder": 5, "Half Subtractor": 4,
    "Full Subtractor": 5, "D Flipflop": 4, "JK Flipflop": 5,
    "8bit Input": 8, "Eight Bit Display": 8, "8bit Display": 8,
    "Square Source": 2, "Ground Component": 1,
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hdl_dependencies(source):
    """Follow literal include dependencies while excluding unrelated testbenches."""
    found = set()
    pending = [source.resolve()]
    while pending:
        path = pending.pop()
        if path in found:
            continue
        found.add(path)
        for include in re.findall(r'`include\s+"([^"]+)"', path.read_text()):
            dependency = (path.parent / include).resolve()
            assert dependency.exists(), f"missing HDL include: {dependency}"
            pending.append(dependency)
    return sorted(found)


def status_of(document):
    status = document["Experiment"]["StatusSave"]
    return json.loads(status) if isinstance(status, str) else status


def position(x, y, z):
    # PhysicsLab stores native coordinates in x,z,y order.
    return f"{x:.6f},{z:.6f},{y:.6f}"


def inspect(document, auto_clock=False, columns=8, rows=4):
    status = status_of(document)
    elements, wires = status["Elements"], status["Wires"]
    by_id = {item["Identifier"]: item for item in elements}
    assert len(by_id) == len(elements), "duplicate physical identifiers"
    histogram = Counter(item["ModelID"] for item in elements)
    assert set(histogram) <= set(PIN_COUNTS), f"unknown physical models: {histogram}"
    for wire in wires:
        for endpoint in ("Source", "Target"):
            assert wire[endpoint] in by_id, "wire refers to a missing element"
            assert 0 <= wire[endpoint + "Pin"] < PIN_COUNTS[by_id[wire[endpoint]]["ModelID"]], "invalid physical pin"
    displays = {}
    inputs = {}
    controls = {}
    for item in elements:
        label = item.get("Label") or ""
        match = re.fullmatch(r"display_bytes\[(\d+):(\d+)\]", label)
        if match:
            high, low = map(int, match.groups())
            assert item["ModelID"] in ("Eight Bit Display", "8bit Display"), "visible bytes require genuine catalog displays"
            assert high == low + 7 and low % 8 == 0, "display byte is not aligned"
            cell = low // 8
            assert cell not in displays, "duplicate display byte"
            displays[cell] = item
        if label == "char_in[7:0]":
            assert item["ModelID"] == "8bit Input", "character input must use one eight-bit input"
            inputs["char_in"] = item
        elif item["ModelID"] == "Logic Input" and label in ("char_commit", "clk", "rst_n", "scroll_up", "scroll_down"):
            controls[label] = item
    assert set(displays) == set(range(columns * rows)), "visible screen has missing or unexpected byte displays"
    assert set(inputs) == {"char_in"}, "missing the single character input"
    expected_controls = {"char_commit", "rst_n", "scroll_up", "scroll_down"}
    if not auto_clock:
        expected_controls.add("clk")
    assert set(controls) == expected_controls, "missing physical controls"
    if auto_clock:
        assert histogram["Square Source"] == 1 and histogram["Ground Component"] == 1, "missing automatic clock source"
    return status, displays, inputs, controls, {
        "elements": len(elements), "wires": len(wires),
        "models": dict(sorted(histogram.items())), "display_rows": rows, "display_columns": columns,
        "display_byte_elements": len(displays), "character_input_elements": 1, "font_conversion": False,
    }


def arrange(document, columns=8, rows=4):
    status, displays, inputs, controls, report = inspect(document, columns=columns, rows=rows)
    # Relayout changes geometry only. Every original identifier, logic property,
    # model, endpoint and wire remains in the self-contained synthesized circuit.
    original_wires = json.dumps(status["Wires"], sort_keys=True)
    original_electrical = {
        item["Identifier"]: {key: value for key, value in item.items() if key not in ("Position", "Rotation")}
        for item in status["Elements"]
    }
    left = -(columns - 1) * 0.17 / 2
    geometry = {"columns": columns, "rows": rows, "cell_index": f"y*{columns}+x", "byte_lane": "display_bytes[cell*8 +: 8]",
                "display_pitch": [0.17, 0.18], "display_origin": [left, 0.82, 0.12], "controls": {}, "status": {}}
    for cell, item in displays.items():
        item["Position"] = position(left + (cell % columns) * 0.17, 0.82 - (cell // columns) * 0.18, 0.12)
        item["Rotation"] = "0,180,0"
    inputs["char_in"]["Position"] = position(-0.70, -0.70, 0.12)
    geometry["character_input"] = {"identifier": inputs["char_in"]["Identifier"], "position": [-0.70, -0.70, 0.12]}
    for index, name in enumerate(("char_commit", "clk", "rst_n", "scroll_up", "scroll_down")):
        x, y = -0.42 + index * 0.28, -0.86
        controls[name]["Position"] = position(x, y, 0.12)
        geometry["controls"][name] = {"identifier": controls[name]["Identifier"], "position": [x, y, 0.12]}
    placed = {item["Identifier"] for item in displays.values()} | {item["Identifier"] for item in inputs.values()} | {
        item["Identifier"] for item in controls.values()}
    status_names = ("ready", "busy", "input_overflow", "input_invalid", "tx_valid", "tx_reply")
    for item in status["Elements"]:
        label = item.get("Label") or ""
        if item["ModelID"] == "Logic Output" and label in status_names:
            x, y = -0.55 + status_names.index(label) * 0.20, -0.20
        elif item["ModelID"] in ("Eight Bit Display", "8bit Display") and label == "tx_char[7:0]":
            x, y = 0.65, -0.50
        else:
            continue
        item["Position"] = position(x, y, 0.12)
        placed.add(item["Identifier"])
        geometry["status"][label] = {"identifier": item["Identifier"], "position": [x, y, 0.12]}
    internals = [item for item in status["Elements"] if item["Identifier"] not in placed]
    # A fixed 64 by 64 grid per layer keeps every component placed and makes the
    # input/display unobstructed. Circuit layers sit behind the display panel.
    for index, item in enumerate(internals):
        offset = index % 4096
        layer = index // 4096
        item["Position"] = position(-0.945 + (offset % 64) * 0.03,
                                    0.945 - (offset // 64) * 0.03, -0.12 - layer * 0.04)
    assert original_wires == json.dumps(status["Wires"], sort_keys=True), "relayout changed electrical wiring"
    assert original_electrical == {
        item["Identifier"]: {key: value for key, value in item.items() if key not in ("Position", "Rotation")}
        for item in status["Elements"]
    }, "relayout changed electrical components"
    document["Experiment"]["StatusSave"] = json.dumps(status, ensure_ascii=False, separators=(",", ":"))
    document["Summary"]["Subject"] = f"Tiny neural chat: byte input and {columns * rows} byte displays"
    document["Summary"]["Description"] = [
        "Self-contained tiny character neural language model; inference runs in the synthesized circuit.",
        "Set the single 8bit Input to an ASCII byte, then pulse char_commit and release it. ASCII 10 submits a prompt.",
        "Hold rst_n low during startup clocks, then high. Scroll Up and Scroll Down move one history line.",
        f"The visible output is {columns * rows} genuine Eight Bit Displays in {columns} columns and {rows} rows. Each shows an ASCII byte value.",
        "No character font, pixel screen, or host text generation is part of the circuit.",
        "The clk input is a manual/test clock. The acceptance runner supplies input and clock edges only.",
    ]
    camera = document["Experiment"].get("CameraSave", "")
    if isinstance(camera, str) and camera:
        camera = json.loads(camera)
        camera["VisionCenter"] = position(0, -0.02, 0.12)
        document["Experiment"]["CameraSave"] = json.dumps(camera, separators=(",", ":"))
    geometry["internal_layers"] = math.ceil(len(internals) / 4096)
    return report, geometry


def add_automatic_clock(document, frequency, columns=8, rows=4):
    """Replace only the manual clock driver with a real catalog square source."""
    assert 0 < frequency <= 20000, "clock frequency must be greater than zero and no more than 20 kHz"
    status, _, _, controls, _ = inspect(document, columns=columns, rows=rows)
    old_clock = controls["clk"]["Identifier"]
    prefix = uuid.UUID("888b82ad-bab0-5354-8b76-ab5350cd01b3")
    source_id, ground_id, gate_id = [str(uuid.uuid5(prefix, name)) for name in ("chat-square", "chat-ground", "chat-clock-buffer")]
    def element(identifier, model, label, properties, statistics, x):
        return {"Identifier": identifier, "ModelID": model, "Label": label,
                "IsBroken": False, "IsLocked": False, "Properties": properties,
                "Statistics": statistics, "Position": position(x, -0.96, 0.12), "Rotation": "0,180,0",
                "DiagramCached": False, "DiagramPosition": {"X": 0, "Y": 0, "Magnitude": 0}, "DiagramRotation": 0}
    status["Elements"] = [item for item in status["Elements"] if item["Identifier"] != old_clock]
    status["Elements"].extend([
        element(source_id, "Square Source", "Auto clock", {"电压": 1.5, "内阻": 0.5, "频率": frequency,
                "偏移": 1.5, "占空比": 0.5, "锁定": 1}, {"电流": 0, "功率": 0, "电压": 0}, -0.70),
        element(ground_id, "Ground Component", "Clock ground", {"锁定": 1}, {"电流": 0}, -0.84),
        element(gate_id, "Yes Gate", "Clock digitizer", {"高电平": 2.5, "低电平": 0.5, "最大电流": 0.1, "锁定": 1}, {}, -0.56),
    ])
    changed_endpoints = 0
    for wire in status["Wires"]:
        for endpoint in ("Source", "Target"):
            if wire[endpoint] == old_clock:
                assert wire[endpoint + "Pin"] == 0
                wire[endpoint] = gate_id
                wire[endpoint + "Pin"] = 1
                changed_endpoints += 1
    assert changed_endpoints, "manual clock was not connected"
    for source, source_pin, target, target_pin in ((source_id, 0, gate_id, 0), (source_id, 1, ground_id, 0)):
        status["Wires"].append({"Source": source, "SourcePin": source_pin, "Target": target,
                               "TargetPin": target_pin, "ColorName": "蓝色导线"})
    document["Experiment"]["StatusSave"] = json.dumps(status, ensure_ascii=False, separators=(",", ":"))
    document["Summary"]["Subject"] = f"Tiny neural chat: automatic clock and {columns * rows} byte displays"
    document["Summary"]["Description"][-1] = (
        f"Automatic {frequency:g} Hz clock uses a genuine Square Source, Ground Component and Yes Gate. "
        "Set rst_n low briefly during startup, then high. No external text generation is used.")
    _, _, _, _, report = inspect(document, auto_clock=True, columns=columns, rows=rows)
    report["clock"] = {"frequency_hz": frequency, "high_voltage": 3, "low_voltage": 0,
                       "duty": 0.5, "threshold_low": 0.5, "threshold_high": 2.5,
                       "source_identifier": source_id, "buffer_identifier": gate_id,
                       "replaced_clock_endpoints": changed_endpoints,
                       "proof_scope": "Core acceptance uses manual digital clock; automatic bridge has a separate native analog threshold test."}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", default="test/0037.chat_ultratiny/tiny_top.v")
    parser.add_argument("--top", default="tiny_top")
    parser.add_argument("--levels", nargs="+", type=int, default=[4])
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--clock-frequency", type=float, default=20000)
    parser.add_argument("--limit", type=int, default=4999)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--rows", type=int, default=2)
    args = parser.parse_args()
    assert 1 <= args.columns <= 10 and 1 <= args.rows <= 8
    binary, repo, output = args.binary.resolve(), args.repo.resolve(), args.output.resolve()
    source = repo / args.source
    output.mkdir(parents=True, exist_ok=True)
    resource = require_shared16()
    weights = source.parent / "model" / "weights.json"
    result = {"resource": resource, "model_weights_sha256": sha256(weights),
              "binary_sha256": sha256(binary), "source_sha256": sha256(source),
              "cgroup": Path("/proc/self/cgroup").read_text().strip(), "area_limit": args.limit, "exports": []}
    result["hdl_sources_sha256"] = {str(path.relative_to(repo)): sha256(path)
                                    for path in hdl_dependencies(source)}
    for level in dict.fromkeys(args.levels):
        assert level in range(1, 5), "synthesis level must be O1 through O4"
        name = f"chat-ultratiny-O{level}"
        raw = output / (name + "-raw.sav")
        started = time.monotonic()
        command = [str(binary), str(raw), str(source), "--top", args.top, f"-O{level}",
                   "--compact-io", "--strict-export", "--report", "--layout", "fast"]
        completed = subprocess.run(command, cwd=repo, text=True, capture_output=True, timeout=args.timeout)
        log = completed.stdout + completed.stderr
        (output / (name + ".log")).write_text(log)
        assert completed.returncode == 0, f"chat converter failed at O{level}; see {name}.log"
        assert re.search(r"\blayout=.*?\bskipped=0\b", log), "some synthesized components were not placed"
        document = json.loads(raw.read_text())
        report, geometry = arrange(document, args.columns, args.rows)
        save = output / (name + ".sav")
        save.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n")
        (output / (name + "-geometry.json")).write_text(json.dumps(geometry, indent=2) + "\n")
        inspect(json.loads(save.read_text()), columns=args.columns, rows=args.rows)
        report.update({"level": level, "save": save.name, "sha256": sha256(save), "raw_sha256": sha256(raw),
                       "seconds": round(time.monotonic() - started, 3), "command": command,
                       "electrical_relayout_unchanged": True, "within_limit": report["elements"] <= args.limit})
        result["exports"].append(report)
        automatic = json.loads(json.dumps(document))
        automatic_report = add_automatic_clock(automatic, args.clock_frequency, args.columns, args.rows)
        automatic_save = output / (name + "-automatic.sav")
        automatic_save.write_text(json.dumps(automatic, ensure_ascii=False, separators=(",", ":")) + "\n")
        report["automatic_save"] = automatic_save.name
        report["automatic_sha256"] = sha256(automatic_save)
        report["automatic"] = automatic_report
        report["automatic_within_limit"] = automatic_report["elements"] <= args.limit
        print(json.dumps(report), flush=True)
        # Persist completed exports even if a later, slower optimization times out.
        (output / "export-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    assert sha256(weights) == result["model_weights_sha256"], "weights changed during export"
    assert sha256(binary) == result["binary_sha256"], "compiler changed during export"
    assert sha256(source) == result["source_sha256"], "top source changed during export"
    assert result["hdl_sources_sha256"] == {path: sha256(repo / path) for path in result["hdl_sources_sha256"]}, "chat HDL changed during export"
    if len(result["exports"]) > 1:
        first, best = result["exports"][0], min(result["exports"], key=lambda item: item["elements"])
        result["optimization"] = {"baseline_elements": first["elements"], "best_elements": best["elements"],
                                  "saved_elements": first["elements"] - best["elements"], "best_level": best["level"]}
    best = min(result["exports"], key=lambda item: item["elements"])
    result["passed"] = best["within_limit"] and best["automatic_within_limit"]
    (output / "export-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    assert result["passed"], f"best complete SAV exceeds the {args.limit} component limit"


if __name__ == "__main__":
    main()
