#!/usr/bin/env python3
"""Stage a byte-identical core with another exact paired ROM factorization."""
import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--exporter', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--low-bits', type=int, required=True)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.output.resolve()
    assert not out.exists(), 'Preserve all previous staged sources'
    base = source/'test/0035.chat_llm'
    before = {str(p):sha(p) for p in source.rglob('*') if p.is_file()}
    shutil.copytree(source, out, ignore=shutil.ignore_patterns('__pycache__'))
    model = out/'test/0035.chat_llm/model'
    previous = model/'weights.v'
    previous.rename(model/'previous-paired-weights.v')
    for sidecar in model.glob('weights.v.*.json'):
        sidecar.rename(sidecar.with_name('previous-'+sidecar.name))
    subprocess.run(['python3', str(args.exporter.resolve()), '--weights', str(model/'weights.json'),
                    '--output', str(model/'weights.v'), '--low-bits', str(args.low_bits)], check=True)
    architecture = json.loads((out/'architecture.json').read_text())
    architecture.update(rom_sha256=sha(model/'weights.v'),
                        exact_paired_rom_low_bits=args.low_bits,
                        previous_paired_rom_sha256=sha(base/'model/weights.v'),
                        paired_rom_proof_pending=True,
                        source_variant=str(source), source_variant_sha256=before,
                        staging_helper_sha256=sha(Path(__file__).resolve()),
                        paired_rom_exporter_sha256=sha(args.exporter.resolve()))
    assert sha(out/'test/0035.chat_llm/chat_lm.v') == sha(base/'chat_lm.v')
    assert sha(model/'weights.json') == sha(base/'model/weights.json')
    assert before == {str(p):sha(p) for p in source.rglob('*') if p.is_file()}
    (out/'architecture.json').write_text(json.dumps(architecture, indent=2)+'\n')
    print(json.dumps({key:architecture[key] for key in ('core_sha256','rom_sha256','weights_sha256',
                        'exact_paired_rom_low_bits')}, indent=2))


if __name__ == '__main__':
    main()
