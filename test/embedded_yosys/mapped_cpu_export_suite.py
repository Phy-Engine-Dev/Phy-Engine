#!/usr/bin/env python3
"""Synthesize CPU program fixtures to real saves and simulate the loaded saves."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--runner", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--level", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    binary, runner, repo, output = (p.resolve() for p in (args.binary, args.runner, args.repo, args.output))
    output.mkdir(parents=True, exist_ok=True)
    records = []
    for kind, directory in [("8086", "0033.8086_subset"), ("riscv", "0034.riscv_compact")]:
        manifest_path = repo / "test" / directory / "mapped_programs.json"
        manifest = json.loads(manifest_path.read_text())
        source = manifest_path.parent / manifest["source"]
        cases = manifest.get("cases", [manifest])
        for case in cases:
            top = case["top"]
            name = f"{top}-O{args.level}"
            save = output / (name + ".sav")
            started = time.monotonic()
            compiled = subprocess.run(
                [str(binary), str(save), str(source), "--top", top, f"-O{args.level}", "--strict-export"],
                text=True, capture_output=True, timeout=180,
            )
            (output / (name + ".log")).write_text(compiled.stdout + compiled.stderr)
            if compiled.returncode:
                raise RuntimeError(f"{top} export failed; inspect {output / (name + '.log')}")
            saved = json.loads(save.read_text())
            status = json.loads(saved["Experiment"]["StatusSave"])
            records.append({"top": top, "level": args.level, "elements": len(status["Elements"]),
                            "wires": len(status["Wires"]), "export_seconds": round(time.monotonic()-started, 3),
                            "save_sha256": hashlib.sha256(save.read_bytes()).hexdigest()})
        simulated = subprocess.run(
            [str(runner), "--suite-saves", str(manifest_path), kind, str(output), str(args.level)],
            text=True, capture_output=True, timeout=240,
        )
        (output / (kind + "-simulation.log")).write_text(simulated.stdout + simulated.stderr)
        print(simulated.stdout, end="", flush=True)
        if simulated.returncode:
            raise RuntimeError(f"{kind} saved-program simulation failed: {simulated.stderr}")
    (output / "summary.json").write_text(json.dumps({"cgroup": Path("/proc/self/cgroup").read_text().strip(),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(), "exports": records}, indent=2) + "\n")


if __name__ == "__main__":
    main()
