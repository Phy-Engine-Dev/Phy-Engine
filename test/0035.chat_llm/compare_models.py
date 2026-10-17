#!/usr/bin/env python3
"""Fair, standard-library integer evaluation on the same frozen held-out sets."""
import argparse
import hashlib
import json
from pathlib import Path
from evaluate_model import metrics

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--candidate',type=Path,required=True)
    parser.add_argument('--corpus',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    models={name:json.loads(path.read_text()) for name,path in [('baseline',args.baseline),('candidate',args.candidate)]}
    rows=[line.split('\t') for line in args.corpus.read_text().splitlines() if line and not line.startswith('#')]
    result={'baseline_sha256':hashlib.sha256(args.baseline.read_bytes()).hexdigest(),'candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),'corpus_sha256':hashlib.sha256(args.corpus.read_bytes()).hexdigest(),'selection':'Held-out metrics evaluated only after final checkpoint selection; same exact prompts and expected replies for both integer models.'}
    for split in ['validation','test','legacy_holdout']:
        data=[(p,r) for s,p,r in rows if s==split]
        assert data and len({p for p,_ in data})==len(data)
        result[split]={'examples':len(data),'aligned_prompt_sha256':hashlib.sha256(json.dumps(data).encode()).hexdigest()}
        for name,weights in models.items():
            score,probes=metrics(weights,data)
            result[split][name]={'metrics':score,'outputs':probes}
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({s:{m:result[s][m]['metrics'] for m in models} for s in ['validation','test','legacy_holdout']},indent=2))

if __name__=='__main__':main()
