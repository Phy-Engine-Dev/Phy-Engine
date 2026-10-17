#!/usr/bin/env python3
"""Verify Tetris behavior and reloaded physical SAVs against independent Icarus.

Run in the designated SSH Linux 64-GiB cgroup, never by rebuilding unrelated
native tests. Conversion uses the frozen embedded frontend. This script changes
only task fixtures/artifacts and makes no production simulator/compiler changes.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command(argv, log, environment=None, timeout=1800):
    started = time.monotonic()
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run([str(item) for item in argv], text=True, stdout=stream, stderr=subprocess.STDOUT,
                                env=environment, timeout=timeout)
    text = log.read_text(encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"failed ({result.returncode}); inspect {log}")
    return text, round(time.monotonic() - started, 3)


def read_trace(path):
    records = [json.loads(line) for line in path.read_text().splitlines() if line]
    metadata = records.pop(0)["metadata"]
    assert records and records[0]["inputs"]["rst_n"] == 1, "startup must not use an initial manual reset"
    assert all(record["phase"] == index for index, record in enumerate(records)), "trace phase discontinuity"
    assert all(re.fullmatch(r"[0-9a-f]{64}", record["pix_hex"]) for record in records if not record.get("initial_setup")), "oracle contains X/Z or wrong pixel width"
    assert any(record["outputs"].get("paused", 0) for record in records), "oracle missed pause"
    assert any(record["outputs"].get("game_over", 0) for record in records), "oracle missed actual spawn topout"
    assert records[-1]["outputs"]["game_over"] == 0, "oracle missed restart/reset recovery"
    preview_masks = set()
    for record in records:
        if record.get("initial_setup"):
            continue
        frame = int(record["pix_hex"], 16)
        preview_masks.add(sum(((frame >> ((y+1)*16+x+12)) & 1) << (y*4+x) for y in range(4) for x in range(4)))
    metadata["observed_next_preview_masks"] = sorted(preview_masks)
    if not metadata["physical_rng"]:
        assert preview_masks == {0x00f0, 0x0066, 0x0072, 0x0036, 0x0063, 0x0071, 0x0074}, "public trace missed one of seven tetromino previews"
        assert any(record["outputs"].get("lines", 0) == 1 for record in records), "public-only trace missed real line clear"
        assert any(record["outputs"].get("lines", 0) == 2 for record in records), "public-only trace missed adjacent two-line clear"
        assert any(record["outputs"].get("lines", 0) == 4 for record in records), "public-only trace missed adjacent four-line clear"
    else:
        # Native macro specification: SAV adapter seed1; reset dominates edges; feedback includes
        # a constant one. This independent model checks all four probe bits.
        rng, previous_clk = 1, 0
        words = set()
        for record in records:
            inputs = record["inputs"]
            if not inputs["rst_n"]:
                rng = 0
            elif not previous_clk and inputs["clk"]:
                rng = ((rng << 1) & 14) | (((rng >> 3) ^ (rng >> 2) ^ 1) & 1)
            previous_clk = inputs["clk"]
            if record.get("initial_setup"):
                continue
            assert record["outputs"]["rng_bits"] == rng, "independent native RNG recurrence mismatch"
            words.add(rng)
        assert len(words) == 15, "native RNG did not exercise its complete non-locking cycle"
    return metadata, records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--check", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--iverilog-root", type=Path)
    parser.add_argument("--skip-export", action="store_true", help="validate existing task SAV artifacts without duplicate conversion")
    args = parser.parse_args()
    binary, checker, repo, output = (path.resolve() for path in (args.binary, args.check, args.repo, args.output))
    output.mkdir(parents=True, exist_ok=True)
    fixture = repo / "test/0036.tetris16x16"
    ivl = args.iverilog_root.resolve() if args.iverilog_root else repo / "task-tools/iverilog/extracted/usr"
    environment = os.environ.copy()
    environment["LD_LIBRARY_PATH"] = ":".join(dict.fromkeys([
        str(binary.parent), str(checker.parent), str(repo / "build-embedded"),
        environment.get("LD_LIBRARY_PATH", "")]))
    sources = sorted(fixture.glob("*.v")) + sorted(fixture.glob("*.vh")) + sorted(fixture.glob("*.sv"))
    sources += [fixture / "saved_tetris16_sim.cpp", fixture / "export.py", Path(__file__).resolve()]
    hashes = {str(path.relative_to(repo)): sha(path) for path in sources}
    report = {"passed": False, "binary_sha256": sha(binary), "checker_sha256": sha(checker),
              "source_hashes": hashes, "cgroup": Path("/proc/self/cgroup").read_text().strip(),
              "clock_contract": "buttons/RNG settle with clk low, then rise/fall; every phase compares all 256 pixels and binary status via logic_state",
              "startup": "external rst_n starts high; automatic bootstrap is exercised before any manual reset",
              "behavior": {}, "circuits": []}
    try:
        runtime_files = {}
        for name, executable in (("production", binary), ("checker", checker)):
            linked, _ = command(["ldd", executable], output / f"{name}-runtime.log", environment)
            for filename in re.findall(r"(?:=>\s+)?(/\S+)", linked):
                library = Path(filename)
                if library.is_file():
                    runtime_files[str(library)] = sha(library)
        report["runtime_hashes"] = runtime_files
        if not args.skip_export:
            _, seconds = command([sys.executable, fixture / "export.py", "--binary", binary,
                                  "--repo", repo, "--output", output], output / "export-driver.log", environment)
            report["export_seconds"] = seconds
        assert (output / "tetris16-O4.sav").is_file() and (output / "tetris16-O4-random-inputs.sav").is_file(), "missing exported SAVs"
        compile_base = [ivl / "bin/iverilog", "-B", ivl / "lib/x86_64-linux-gnu/ivl",
                        "-g2012", "-I" + str(fixture)]
        behavior = output / "behavior.vvp"
        command(compile_base + ["-s", "tetris16_behavior_tb", "-o", behavior,
                               fixture / "tetris16_behavior_tb.sv", fixture / "tetris16_top.v"],
                output / "behavior-compile.log", environment)
        text, seconds = command([ivl / "bin/vvp", behavior], output / "behavior-run.log", environment)
        match = re.search(r"PASS: (\d+) independent checks", text)
        assert match, "missing directed behavior success receipt"
        report["behavior"] = {"passed": True, "checks": int(match.group(1)), "seconds": seconds,
                              "coverage": ["seven tetrominoes and four mathematical rotations", "walls and stack collision",
                                           "soft/held/hard drop and lock", "stable next preview and promotion", "pause/restart",
                                           "two/four adjacent line clears and exact row shifts", "spawn topout", "14/15 RNG rejection and 0..13 sample mapping", "gravity and no X/Z after reset"]}
        print(f"Independent directed RTL PASS: {match.group(1)} checks", flush=True)
        accepted_frames = []
        for physical, name, save_name in ((0, "random-inputs", "tetris16-O4-random-inputs.sav"),
                                          (1, "physical-rng", "tetris16-O4.sav")):
            executable, oracle = output / f"{name}-oracle.vvp", output / f"{name}-oracle.jsonl"
            command(compile_base + ["-s", "tetris16_trace_tb", "-Ptetris16_trace_tb.PHYSICAL_RNG=" + str(physical),
                                   "-o", executable, fixture / "tetris16_trace_tb.sv", fixture / "tetris16_top.v"],
                    output / f"{name}-oracle-compile.log", environment)
            command([ivl / "bin/vvp", executable, "+OUTPUT=" + str(oracle)],
                    output / f"{name}-oracle-run.log", environment)
            metadata, records = read_trace(oracle)
            _, seconds = command([checker, "--compare", output / save_name, oracle, output / f"{name}-saved-report.json"],
                                 output / f"{name}-saved-run.log", environment)
            receipt = json.loads((output / f"{name}-saved-report.json").read_text())
            assert receipt["passed"] and receipt["saw_pause"] and receipt["saw_game_over"]
            if not physical:
                assert receipt["saw_cleared_lines"], "saved circuit did not execute public line clear"
            else:
                assert len(receipt["physical_rng_words"]) == 15
                accepted_frames = [record for record in records if record["outputs"].get("paused", 0) and not record["outputs"].get("game_over", 0)]
            report["circuits"].append({"save": save_name, "save_sha256": sha(output / save_name),
                                       "oracle_sha256": sha(oracle), "oracle_metadata": metadata,
                                       "seconds": seconds, "maximum_lines": max(record["outputs"].get("lines", 0) for record in records), **receipt})
            print(f"Reloaded {name} SAV/Icarus PASS: {receipt['phases']} phases, {receipt['pixel_bit_checks']} exact pixel checks", flush=True)
        assert accepted_frames, "missing accepted physical paused review frame"
        frame = accepted_frames[0]
        review = {"validated": True, "pix": frame["pix_hex"], **{key: frame["outputs"][key] for key in ("paused", "game_over", "lines")},
                  "caption": "实际 Random Generator4 存档重载逐相位验证通过：暂停帧，10×16 棋盘与 4×4 下一块预览",
                  "source": "physical-rng-oracle.jsonl", "phase": frame["phase"],
                  "validation": "all 256 physical pixels and status matched independent Icarus using exact logic_state"}
        frame_path = output / "review-frame.json"
        frame_path.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n")
        command([sys.executable, fixture / "export.py", "--render-frame", frame_path,
                 "--geometry", output / "tetris16-O4-geometry.json", "--svg", output / "tetris16-review.svg"],
                output / "review-render.log", environment)
        assert sha(binary) == report["binary_sha256"] and sha(checker) == report["checker_sha256"], "production/check binary changed during validation"
        changed = [name for name, digest in hashes.items() if sha(repo / name) != digest]
        assert not changed, "task source changed during validation: " + ", ".join(changed)
        changed = [name for name, digest in runtime_files.items() if sha(Path(name)) != digest]
        assert not changed, "linked runtime changed during validation: " + ", ".join(changed)
        report["source_and_runtime_stable"] = True
        report["review_frame"] = "review-frame.json"
        report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        (output / "validation-summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
