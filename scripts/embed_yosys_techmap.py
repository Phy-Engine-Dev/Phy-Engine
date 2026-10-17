#!/usr/bin/env python3
"""Embed Yosys's self-contained generic technology map in a C++ header."""

import argparse
import hashlib
from pathlib import Path
import re


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--physicslab-source", type=Path)
    parser.add_argument("--physicslab-genlib-source", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    header = (
        "// Generated from vendored Yosys techlibs/common/techmap.v.\n"
        "// The original copyright and license notices are retained below.\n"
        "#pragma once\n\n"
    )
    sources = [(args.source, "embedded_yosys_techmap")]
    if args.physicslab_source is not None:
        sources.append((args.physicslab_source, "embedded_physicslab_techmap"))
    if args.physicslab_genlib_source is not None:
        sources.append((args.physicslab_genlib_source, "embedded_physicslab_genlib"))
    for path, name in sources:
        source = path.read_text(encoding="utf-8")
        if re.search(r"^\s*`include\b", source, flags=re.MULTILINE):
            raise SystemExit(f"{path.name} includes other files; embed those dependencies before building")
        delimiter = "YMAP_" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
        if f'){delimiter}"' in source:
            raise SystemExit("technology map conflicts with the generated C++ raw-string delimiter")
        header += f'inline constexpr char {name}[] = R"{delimiter}({source}){delimiter}";\n\n'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not args.output.exists() or args.output.read_text(encoding="utf-8") != header:
        args.output.write_text(header, encoding="utf-8")


if __name__ == "__main__":
    main()
