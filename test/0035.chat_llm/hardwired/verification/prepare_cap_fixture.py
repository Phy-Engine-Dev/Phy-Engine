#!/usr/bin/env python3
"""Create a test-only neural tensor that cannot choose natural EOS.

The real exporter compiles this tensor using the same control source as the
learned model. Token 0 is always the unique winner; the core must backpressure
63 copies, force an EOS in slot 64, then become idle. This fixture is never a
quality candidate or a shipped model.
"""
import argparse
import json
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--keep-fixed-diagonal",action="store_true",help="retain the actual fixed residual diagonal; only identity/power-of-two may use folded INIT")
    args=parser.parse_args()
    weights=json.loads(args.weights.read_text())
    diagonal=weights.get("fixed_residual_diagonal",0)
    if args.keep_fixed_diagonal:
        if not isinstance(diagonal,int) or not diagonal:
            raise ValueError("the kept residual must be an explicitly declared nonzero fixed diagonal")
        if any(weights["wh"][index][index]!=diagonal for index in range(weights["hidden"])):
            raise ValueError("Wh does not contain the declared fixed identity diagonal")
    for name in ("wx","wh","wc","wo","wp"):
        if name in weights:
            weights[name]=[[0 for _ in row] for row in weights[name]]
    for name in ("bh","bo"):
        weights[name]=[0 for _ in weights[name]]
    weights["bo"][0]=1
    # Every Wh entry above is now zero, including any fixed identity residual.
    # Keep the declared effective precision, but report the actual fixed term.
    if "fixed_residual_diagonal" in weights:
        weights["fixed_residual_diagonal"]=diagonal if args.keep_fixed_diagonal else 0
    if args.keep_fixed_diagonal:
        for index in range(weights["hidden"]):
            weights["wh"][index][index]=diagonal
    weights["test_only_fixture"]="Unique token-0 winner and no natural EOS; verify 63 visible plus EOS deadline"
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(weights,indent=2)+"\n")


if __name__=="__main__":
    main()
