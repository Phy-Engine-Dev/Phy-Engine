#!/usr/bin/env python3
"""Compare a linked synthesis pipeline with frozen physical CPU baselines.

Run in the designated SSH Linux cgroup. The simulator can be an immutable
baseline binary: exported SAVs, rather than the candidate's PE representation,
are the functional contract. Architecture, reset and instruction latency stay
fixed during these technology-mapping comparisons.
"""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


PIN_COUNTS = {
    "Logic Input": 1, "Logic Output": 1, "No Gate": 2, "Yes Gate": 2,
    "And Gate": 3, "Or Gate": 3, "Nand Gate": 3, "Nor Gate": 3,
    "Xor Gate": 3, "Xnor Gate": 3, "Imp Gate": 3, "Nimp Gate": 3,
    "Half Adder": 4, "Full Adder": 5, "Half Subtractor": 4, "Full Subtractor": 5, "Multiplier": 8,
    "D Flipflop": 4, "JK Flipflop": 5, "Counter": 6,
    "8bit Input": 8, "Eight Bit Display": 8, "8bit Display": 8,
}
CPU_CASES = [
    ("rv32i_top", "test/0034.riscv_compact/rv32i_top.v", "riscv"),
    ("rv32i_core", "test/0034.riscv_compact/rv32i_top.v", "riscv"),
    ("x8086_top", "test/0033.8086_subset/x8086_top.v", "8086"),
    ("x8086_core", "test/0033.8086_subset/x8086_top.v", "8086"),
]
APPROVED_HALF_ADDER_DELTA = {
    "path": "include/phy_engine/model/models/digital/combinational/half_adder.h",
    "old_sha256": "8b8ed00f5d43088d43a5a258f02473a9c338ea9dc9373f1d0846facd30cd7bd4",
    "new_sha256": "87c1677579b59626e2d5be0338748b8922a92e229b66873ffdf4816a107c0170",
    "reason": "publish a connected HalfAdder output when the other output is disconnected",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_save(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    status = document["Experiment"]["StatusSave"]
    status = json.loads(status) if isinstance(status, str) else status
    elements, wires = status["Elements"], status["Wires"]
    by_id = {element["Identifier"]: element for element in elements}
    if len(by_id) != len(elements):
        raise AssertionError("duplicate physical element identifiers")
    histogram = Counter(element["ModelID"] for element in elements)
    if set(histogram) - PIN_COUNTS.keys():
        raise AssertionError(f"unvalidated physical models: {set(histogram)-PIN_COUNTS.keys()}")
    parents = {}
    def root(endpoint):
        parents.setdefault(endpoint, endpoint)
        while parents[endpoint] != endpoint:
            parents[endpoint] = parents[parents[endpoint]]
            endpoint = parents[endpoint]
        return endpoint
    for wire in wires:
        for endpoint in ("Source", "Target"):
            element = by_id[wire[endpoint]]
            if not 0 <= wire[endpoint + "Pin"] < PIN_COUNTS[element["ModelID"]]:
                raise AssertionError("invalid physical wire endpoint")
        source = (wire["Source"], wire["SourcePin"])
        target = (wire["Target"], wire["TargetPin"])
        parents[root(source)] = root(target)
    net_sizes = Counter(root(endpoint) for endpoint in list(parents))
    return {"elements": len(elements), "wires": len(wires),
            "models": dict(sorted(histogram.items())), "save_sha256": sha(path),
            "connected_physical_nets": len(net_sizes),
            "physical_max_net_degree": max(net_sizes.values(), default=0)}


def run(command, log_path, environment=None, timeout=240):
    started = time.monotonic()
    completed = subprocess.run(command, text=True, capture_output=True,
                               env=environment, timeout=timeout)
    text = completed.stdout + completed.stderr
    log_path.write_text(text, encoding="utf-8")
    if completed.returncode:
        raise RuntimeError(f"command failed ({completed.returncode}); inspect {log_path}")
    return text, round(time.monotonic()-started, 3)


def simulator_environment(executable):
    environment = os.environ.copy()
    # Pin the SAV adapter's C-ABI implementation alongside its executable.
    environment["LD_LIBRARY_PATH"] = str(executable.parent)
    return environment


def report_number(text, pattern):
    match = re.search(pattern, text)
    if not match:
        raise AssertionError(f"missing CLI report field: {pattern}")
    return int(match.group(1))


def export(binary, source, top, level, output, strict=True):
    name = f"{top}-O{level}"
    save, log = output / (name + ".sav"), output / (name + ".log")
    environment = os.environ.copy()
    environment["PATH"] = "/nonexistent-no-external-synthesis"
    command = [str(binary), str(save), str(source), "--top", top,
               f"-O{level}", "--report"]
    if strict:
        command.append("--strict-export")
    text, seconds = run(command, log, environment)
    if report_number(text, r"\blayout=.*?\bskipped=(\d+)"):
        raise AssertionError(f"{name} left physical elements unplaced")
    record = {"top": top, "level": level, "seconds": seconds,
              "strict_export": strict,
              "yosys_cells": report_number(text, r"Yosys cells=(\d+)"),
              "pe_models": report_number(text, r"imported PE models=(\d+)"),
              **inspect_save(save)}
    selected = re.search(r"requested O\d+ selected O(\d+)", text)
    if selected:
        record["selected_level"] = int(selected.group(1))
    candidate = re.search(r"\bcandidate=(\S+)", text)
    if candidate:
        record["selected_candidate"] = candidate.group(1)
    for field, pattern in [("estimated_wires", r"estimated wires=(\d+)"),
                           ("estimated_max_net_degree", r"max net degree=(\d+)")]:
        match = re.search(pattern, text)
        if match:
            record[field] = int(match.group(1))
    if record["elements"] != report_number(text, r"PhysicsLab elements=(\d+)"):
        raise AssertionError("CLI element count disagrees with actual SAV")
    if not strict:
        record["lossy_async_reset_reference"] = True
        record["async_reset_conversion_warnings"] = text.count("Asynchronous reset converted")
    return record


def halt_cycles(text):
    return {name: int(cycle) for name, cycle in re.findall(
        r"(\w+): Mapped \w+ CPU passed, halt cycle (\d+)", text)}


def frozen_contract_hashes(repo, baseline, approval_manifest=None):
    hashes = json.loads((baseline / "source-hashes.json").read_text())
    prefixes = ("test/0016.risc-v/", "test/0026.8086/",
                "test/0033.8086_subset/", "test/0034.riscv_compact/",
                "include/phy_engine/circuits/", "include/phy_engine/model/")
    protected = {path: digest for path, digest in hashes.items()
                 if path.startswith(prefixes) and Path(path).suffix in (".v", ".vh", ".json", ".h")}
    rules = {APPROVED_HALF_ADDER_DELTA["path"]: APPROVED_HALF_ADDER_DELTA}
    if approval_manifest is not None:
        for entry in json.loads(approval_manifest.read_text())["deltas"]:
            path = entry["path"]
            if not path.startswith(("include/phy_engine/circuits/", "include/phy_engine/model/")):
                raise AssertionError("contract approval cannot change CPU architecture: "+path)
            if not entry.get("reason") or not entry.get("proof_receipts"):
                raise AssertionError("approved engine/model delta requires a reason and immutable proof receipts")
            for key in ("old_sha256", "new_sha256"):
                if not re.fullmatch(r"[0-9a-f]{64}", entry[key]):
                    raise AssertionError("invalid exact contract hash: "+path)
            for receipt in entry["proof_receipts"]:
                proof = Path(receipt["path"])
                if not proof.is_absolute():
                    proof = repo/proof
                if not proof.is_file() or sha(proof) != receipt["sha256"]:
                    raise AssertionError("approved contract proof changed: "+str(proof))
            if path in rules and any(entry[key] != rules[path][key] for key in ("old_sha256", "new_sha256")):
                raise AssertionError("approval manifest conflicts with an existing approved delta: "+path)
            rules[path] = entry
    changed, approved = [], []
    for path, digest in list(protected.items()):
        actual = sha(repo/path) if (repo/path).is_file() else None
        if actual != digest:
            rule = rules.get(path)
            if rule and digest == rule["old_sha256"] and actual == rule["new_sha256"]:
                approved.append(rule)
                protected[path] = actual
            else:
                changed.append(path)
    if changed:
        raise AssertionError(f"architecture or engine contract differs from baseline: {changed}")
    return protected, approved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--runner", required=True, type=Path)
    parser.add_argument("--trace", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--include-original", action="store_true",
                        help="also benchmark strict lossless export of the full original; its functional async oracle is separate")
    parser.add_argument("--approved-contract-deltas", type=Path,
                        help="exact engine/model hash changes with pinned regression proof receipts; CPU RTL remains frozen")
    args = parser.parse_args()
    binary, runner, trace, repo, baseline, output = (
        path.resolve() for path in (args.binary, args.runner, args.trace, args.repo, args.baseline, args.output))
    output.mkdir(parents=True, exist_ok=True)
    protected, approved_deltas = frozen_contract_hashes(repo, baseline, args.approved_contract_deltas)
    result = {"binary_sha256": sha(binary), "runner_sha256": sha(runner),
              "validator_sha256": sha(Path(__file__)),
              "trace_binary_sha256": sha(trace),
              "runner_library_sha256": sha(runner.parent/"libphyengine.so"),
              "trace_library_sha256": sha(trace.parent/"libphyengine.so"),
              "approved_combinational_model_deltas": [entry for entry in approved_deltas
                                                       if entry["path"] == APPROVED_HALF_ADDER_DELTA["path"]],
              "approved_contract_deltas": approved_deltas,
              "approval_manifest_sha256": sha(args.approved_contract_deltas) if args.approved_contract_deltas else None,
              "cgroup": Path("/proc/self/cgroup").read_text().strip(),
              "baseline": str(baseline), "exports": [], "programs": [], "passed": False}
    summary_path = output / "summary.json"
    baseline_area = json.loads((baseline / "cpu-exports/summary.json").read_text())
    baseline_counts = {(entry["top"], entry["level"]): entry["elements"]
                       for entry in baseline_area["exports"]}
    try:
        reference = baseline / "pipeline_reference.json"
        if reference.is_file():
            reference_report = json.loads(reference.read_text())
            demo_cycles = {entry["top"]: entry["demo_halt_cycle"]
                           for entry in reference_report["exports"]
                           if entry["level"] == 4 and "demo_halt_cycle" in entry}
            result["pipeline_reference_sha256"] = sha(reference)
        else:
            # A fresh baseline can establish its public demo timing directly
            # from its immutable simulator and already frozen actual SAVs.
            demo_cycles = {}
            for top, _, kind in CPU_CASES:
                if top.endswith("_top"):
                    frozen_runner = baseline/"bin/mapped_cpu_sim"
                    text, _ = run([str(frozen_runner), "--sav",
                                   str(baseline/"cpu-exports"/f"{top}-O4.sav"),
                                   kind, "4", top, "100000"], output/f"baseline-{top}-simulation.log",
                                  simulator_environment(frozen_runner))
                    demo_cycles[top] = report_number(text, r"halt cycle (\d+)")
        result["baseline_demo_halt_cycles"] = demo_cycles
        for top, relative_source, kind in CPU_CASES:
            previous = None
            for level in range(1, 5):
                record = export(binary, repo/relative_source, top, level, output)
                result["exports"].append(record)
                if record["elements"] > baseline_counts[top, level]:
                    raise AssertionError(f"{top} O{level} regressed against frozen actual SAV cost")
                if previous and (record["elements"] > previous["elements"] or
                                 record["pe_models"] > previous["pe_models"]):
                    raise AssertionError(f"{top} O{level} violates monotonic physical costs")
                if level == 4 and record["elements"] > 5000:
                    raise AssertionError(f"{top} exceeds 5000 actual elements")
                previous = record
                # Keep all profile-level demo circuits behaviorally checked.
                if top.endswith("_top"):
                    text, seconds = run([str(runner), "--sav", str(output/f"{top}-O{level}.sav"),
                                         kind, str(level), top, "100000"],
                                        output/f"{top}-O{level}-simulation.log", simulator_environment(runner))
                    record["demo_simulation_seconds"] = seconds
                    record["demo_halt_cycle"] = report_number(text, r"halt cycle (\d+)")
                    if record["demo_halt_cycle"] != demo_cycles[top]:
                        raise AssertionError(f"{top} O{level} changed its demo instruction latency")
                    text, seconds = run([str(trace), str(baseline/"cpu-exports"/f"{top}-O{level}.sav"),
                                         str(output/f"{top}-O{level}.sav"), "100000",
                                         str(output/f"{top}-O{level}-trace.jsonl")],
                                        output/f"{top}-O{level}-trace.log", simulator_environment(trace), timeout=360)
                    record["trace_seconds"] = seconds
                    record["trace"] = json.loads(text.splitlines()[-1])
                print(json.dumps(record), flush=True)

        reference_cycles = {}
        for kind in ("8086", "riscv"):
            reference_cycles.update(halt_cycles((baseline/"mapped-program-saves"/
                                                 f"{kind}-simulation.log").read_text()))
        baseline_programs = json.loads((baseline/"mapped-program-saves/summary.json").read_text())
        program_counts = {entry["top"]: entry["elements"] for entry in baseline_programs["exports"]}
        fixture_count = 0
        for kind, directory in (("8086", "0033.8086_subset"), ("riscv", "0034.riscv_compact")):
            manifest_path = repo/"test"/directory/"mapped_programs.json"
            manifest = json.loads(manifest_path.read_text())
            fixtures = manifest.get("cases", [manifest])
            for fixture in fixtures:
                top = fixture["top"]
                record = export(binary, manifest_path.parent/manifest["source"], top, 4, output)
                if record["elements"] > program_counts[top]:
                    raise AssertionError(f"{top} program SAV regressed in actual physical cost")
                result["programs"].append(record)
                fixture_count += 1
            text, seconds = run([str(runner), "--suite-saves", str(manifest_path), kind,
                                 str(output), "4"], output/f"{kind}-program-simulation.log",
                                simulator_environment(runner), timeout=360)
            actual_cycles = halt_cycles(text)
            expected_cycles = {fixture["top"]: reference_cycles[fixture["top"]] for fixture in fixtures}
            if actual_cycles != expected_cycles:
                raise AssertionError(f"{kind} instruction latency changed: {actual_cycles} != {expected_cycles}")
            result[kind+"_program_simulation_seconds"] = seconds
            result[kind+"_program_halt_cycles"] = actual_cycles
            print(text, end="", flush=True)
            for fixture in fixtures:
                top = fixture["top"]
                text, seconds = run([str(trace), str(baseline/"mapped-program-saves"/f"{top}-O4.sav"),
                                     str(output/f"{top}-O4.sav"), str(fixture.get("clock_budget", 100000)),
                                     str(output/f"{top}-O4-trace.jsonl")],
                                    output/f"{top}-O4-trace.log", simulator_environment(trace), timeout=600)
                record = next(entry for entry in result["programs"] if entry["top"] == top)
                record["trace_seconds"] = seconds
                record["trace"] = json.loads(text.splitlines()[-1])
                if record["trace"]["halt_cycle"] != expected_cycles[top]:
                    raise AssertionError(f"{top} per-clock trace changed its halt cycle")
        if fixture_count != 13:
            raise AssertionError(f"expected all 13 saved CPU programs, got {fixture_count}")
        result["saved_program_count"] = fixture_count
        if args.include_original:
            result["full_original_reference"] = [
                export(binary, repo/"test/0016.risc-v/risc-v.v", "riscv_top", level, output, strict=True)
                for level in range(1, 5)]
        changed = [path for path, digest in protected.items() if sha(repo/path) != digest]
        if changed:
            raise AssertionError(f"architecture or engine changed during verification: {changed}")
        result["unchanged_architecture_and_stateful_engine"] = not any(
            entry["path"].startswith("include/phy_engine/circuits/") for entry in approved_deltas)
        result["architecture_unchanged_from_baseline"] = True
        result["approved_engine_contracts_stable_during_run"] = True
        result["protected_files_unchanged_during_run"] = True
        result["per_clock_public_output_traces_passed"] = True
        result["monotonic_O1_to_O4"] = True
        result["passed"] = True
    except Exception as error:
        result["error"] = str(error)
        raise
    finally:
        summary_path.write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print(f"Physical pipeline PASS: 16 CPU exports, all 13 saved programs, monotonic O1..O4; {summary_path}")


if __name__ == "__main__":
    main()
