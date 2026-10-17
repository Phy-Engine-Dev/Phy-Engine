#!/usr/bin/env python3
"""Independent RTL oracle versus source/JSON and strict saved async-reset circuits.

Run only in the designated SSH Linux test cgroup. Icarus is the independent
oracle; synthesis uses the linked product frontend and the SAV is loaded through
the public physical-circuit adapter. Baseline failures are negative controls.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from pipeline_regression import inspect_save


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command(argv, log, expect_success=True, environment=None):
    result = subprocess.run(argv, text=True, capture_output=True, timeout=300, env=environment)
    log.write_text(result.stdout+result.stderr)
    if expect_success and result.returncode:
        raise RuntimeError(f"failed ({result.returncode}); inspect {log}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--check", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--baseline-binary", type=Path)
    parser.add_argument("--original-all-levels", action="store_true")
    parser.add_argument("--iverilog-root", type=Path,
                        help="isolated tools root containing bin/iverilog, bin/vvp and lib/x86_64-linux-gnu/ivl")
    args = parser.parse_args()
    binary, check, repo, output = (
        path.resolve() for path in (args.binary, args.check, args.repo, args.output))
    output.mkdir(parents=True, exist_ok=True)
    fixture = repo/"test/embedded_yosys/async_reset_fixture.v"
    bench = repo/"test/embedded_yosys/async_reset_oracle_tb.v"
    original = repo/"test/0016.risc-v/risc-v.v"
    original_bench = repo/"test/embedded_yosys/original_riscv_async_oracle_tb.v"
    ivl = args.iverilog_root.resolve() if args.iverilog_root else repo/"task-tools/iverilog/extracted/usr"
    environment = os.environ.copy()
    environment["LD_LIBRARY_PATH"] = ":".join(
        dict.fromkeys([str(binary.parent), str(check.parent), str(repo/"build-embedded"),
                       environment.get("LD_LIBRARY_PATH", "")]))
    synthesis_environment = {**environment, "PATH": "/nonexistent-no-external-synthesis"}
    sources = [fixture, bench, original, original_bench, original.parent/"riscv_rom.vh",
               repo/"test/embedded_yosys/async_reset_roundtrip.cpp",
               repo/"test/embedded_yosys/mapped_cpu_circuit.h",
               repo/"test/embedded_yosys/saved_circuit_io.h", Path(__file__).resolve(),
               repo/"test/embedded_yosys/pipeline_regression.py"]
    contracts = list((repo/"include/phy_engine/circuits").rglob("*.h"))
    contracts += list((repo/"include/phy_engine/model/models").rglob("*.h"))
    contracts += [repo/"include/phy_engine/phy_lab_wrapper/async_reset.h",
                  repo/"include/phy_engine/phy_lab_wrapper/pe_to_pl.h",
                  repo/"include/phy_engine/phy_lab_wrapper/pe_sim.h",
                  repo/"src/yosys_netlist.cpp", repo/"src/embedded_yosys.cpp"]
    hashes = {str(path.relative_to(repo)): sha(path) for path in sources+contracts}
    report = {"binary_sha256": sha(binary), "check_sha256": sha(check),
              "source_and_engine_hashes": hashes,
              "timing_contract": {
                  "data_enable": "settled with clock held before an edge; feedback/enable gates require setup",
                  "reset_clock": "assertion or release may change atomically with either clock edge",
                  "sampling": "four-state outputs compared after settling; only RTL-unspecified startup bits are unconstrained"},
              "cgroup": Path("/proc/self/cgroup").read_text().strip(),
              "oracles": {}, "circuits": [], "passed": False}
    oracles = {}
    try:
        runtime_files = {}
        for name, executable in (("production", binary), ("checker", check)):
            linked = command(["ldd", str(executable)], output/f"{name}-runtime.log", environment=environment)
            for filename in re.findall(r"(?:=>\s+)?(/\S+)", linked.stdout):
                library = Path(filename)
                if library.is_file():
                    runtime_files[str(library)] = sha(library)
        report["runtime_hashes"] = runtime_files
        specifications = [("cold-low", bench, "async_reset_oracle_tb", 0),
                          ("cold-high", bench, "async_reset_oracle_tb", 1),
                          ("original-riscv", original_bench, "original_riscv_async_oracle_tb", None)]
        for name, testbench, test_top, initial_clock in specifications:
            oracle, executable = output/f"{name}-oracle.txt", output/f"{name}-oracle.vvp"
            argv = [str(ivl/"bin/iverilog"), "-B", str(ivl/"lib/x86_64-linux-gnu/ivl"),
                    "-g2012", "-I"+str(bench.parent), "-I"+str(original.parent),
                    "-s", test_top, "-o", str(executable), str(testbench)]
            if initial_clock is not None:
                argv.append(f"-P{test_top}.INITIAL_CLK={initial_clock}")
            command(argv, output/f"{name}-oracle-compile.log")
            command([str(ivl/"bin/vvp"), str(executable), "+OUTPUT="+str(oracle)],
                    output/f"{name}-oracle-run.log")
            lines = oracle.read_text().splitlines()
            report["oracles"][name] = {"sha256": sha(oracle), "phases": len(lines)-1,
                                       "metadata": json.loads(lines[0])}
            oracles[name] = oracle
            print(f"Independent RTL {name} PASS: {len(lines)-1} phases", flush=True)
        cases = [(fixture, top, list(range(1, 5)), ["cold-low", "cold-high"])
                 for top in ("async_reset_fixture", "async_reset_fixture_reverse")]
        cases.append((original, "riscv_top", list(range(1, 5)) if args.original_all_levels else [4],
                      ["original-riscv"]))
        for source, top, levels, oracle_names in cases:
            for level in levels:
                key = f"{top}-O{level}"
                save = output/f"{key}.sav"
                command([str(binary), str(save), str(source), "--top", top,
                         f"-O{level}", "--strict-export", "--report"], output/f"{key}-export.log",
                        environment=synthesis_environment)
                if "Asynchronous reset converted" in (output/f"{key}-export.log").read_text():
                    raise AssertionError("strict export still reported asynchronous-reset conversion")
                checks = []
                for name in oracle_names:
                    command([str(check), str(source), str(oracles[name]), str(save), str(level), top,
                             str(output/f"{key}-{name}-netlist.json")],
                            output/f"{key}-{name}-simulation.log", environment=synthesis_environment)
                    checks.append({"oracle": name, "phases": report["oracles"][name]["phases"], "passed": True})
                    print(f"Lossless async RTL/JSON/strict-SAV {key} {name} PASS", flush=True)
                report["circuits"].append({**inspect_save(save), "top": top, "level": level,
                                           "checks": checks, "passed": True})
        if args.baseline_binary:
            baseline = args.baseline_binary.resolve()
            strict_save = output/"baseline-strict.sav"
            rejected = command([str(baseline), str(strict_save), str(fixture), "--top", "async_reset_fixture",
                                "-O4", "--strict-export"], output/"baseline-strict-export.log", expect_success=False,
                               environment={**environment, "LD_LIBRARY_PATH": str(baseline.parent)})
            if not rejected.returncode or strict_save.exists():
                raise AssertionError("old baseline unexpectedly accepted lossless async reset")
            lossy_save = output/"baseline-lossy.sav"
            command([str(baseline), str(lossy_save), str(fixture), "--top", "async_reset_fixture", "-O4"],
                    output/"baseline-lossy-export.log",
                    environment={**environment, "LD_LIBRARY_PATH": str(baseline.parent)})
            mismatch = command([str(check), str(fixture), str(oracles["cold-low"]), str(lossy_save), "4",
                                "async_reset_fixture"], output/"baseline-lossy-simulation.log",
                               expect_success=False, environment=synthesis_environment)
            if not mismatch.returncode or "loaded-SAV=" not in mismatch.stderr:
                raise AssertionError("old lossy SAV did not demonstrate a reset-state mismatch")
            report["baseline_negative_control"] = {
                "binary_sha256": sha(baseline), "strict_export_rejected": True,
                "saved_reset_mismatch": mismatch.stderr.strip()}
        if sha(binary) != report["binary_sha256"] or sha(check) != report["check_sha256"]:
            raise AssertionError("production/check binary changed during asynchronous validation")
        changed = [name for name, digest in hashes.items() if sha(repo/name) != digest]
        if changed:
            raise AssertionError("source/engine changed during asynchronous validation: "+", ".join(changed))
        changed_runtime = [name for name, digest in runtime_files.items() if sha(Path(name)) != digest]
        if changed_runtime:
            raise AssertionError("linked runtime changed during asynchronous validation: "+", ".join(changed_runtime))
        report["source_and_engine_stable"] = True
        report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        (output/"summary.json").write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
