#!/usr/bin/env python3
"""Export a timed PyTorch checkpoint into the exact integer hardware format.

--candidate produces only an area prototype. --final requires evidence of at
least 1,800 actual optimizer seconds, independent tests, and validation selection.
"""
import argparse
import json
import shutil
import re
from pathlib import Path
import train_model as lm

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--weights',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--report',type=Path)
    parser.add_argument('--corpus',type=Path)
    parser.add_argument('--final',action='store_true')
    args=parser.parse_args()
    weights=json.loads(args.weights.read_text())
    base=Path(__file__).parent
    args.output.mkdir(parents=True,exist_ok=True)
    model=args.output/'model';model.mkdir(exist_ok=True)
    (model/'weights.json').write_text(json.dumps(weights,indent=2)+'\n')
    values=lm.export_verilog(weights,model)
    source=(base/'chat_lm.v').read_text()
    for parameter,value in [('HIDDEN',weights['hidden']),('WEIGHT_FRACTION',weights['weight_fraction_bits']),('WEIGHT_BITS',weights['weight_bits']),('CONDITIONAL',int('wp' in weights)),('INDEPENDENT_CONTEXT',int('wc' in weights))]:
        source=re.sub(r'parameter integer '+parameter+r' = \d+,','parameter integer '+parameter+' = %d,' % value,source)
    (args.output/'chat_lm.v').write_text(source)
    info=dict(kind='area prototype; not final quality acceptance',hidden=weights['hidden'],weight_bits=weights['weight_bits'],weight_fraction_bits=weights['weight_fraction_bits'],hidden_scale=64,learned_parameters=len(values),hardware_rom_explicit_nonzero_words=sum(': value =' in line and 'default:' not in line for line in (model/'weights.v').read_text().splitlines()))
    if args.final:
        assert args.report and args.corpus
        report=json.loads(args.report.read_text())
        assert report['actual_optimizer_seconds']>=1800
        assert report['requested_actual_training_seconds']>=1800
        assert report['passed'] and report['independent_test']['examples']>=100
        info.update(kind='selected genuine neural hardware model',architecture=report.get('architecture','quantized clipped Elman character recurrent language model'),vocabulary=30,alphabet=lm.ALPHABET,tokens={'separator':lm.SEP,'eos':lm.EOS,'bos':lm.BOS},scale=weights['weight_scale'],training_framework=report['framework'],torch_version=report['torch_version'],cuda_version=report['cuda_version'],gpu=report['gpu'],gpu_uuid=report['gpu_uuid'],actual_optimizer_seconds=report['actual_optimizer_seconds'],optimizer_steps=report['optimizer_steps'],start_utc=report['start_utc'],end_training_utc=report['end_training_utc'],corpus_sha256=report['corpus_sha256'],training=report['training'],validation=report['validation'],independent_test=report['independent_test'],legacy_holdout=report['legacy_holdout'],limitations='Small English dialogue domain; genuine learned integer recurrent model, no general knowledge, host inference, or runtime reply lookup. Report independent held-out results without claiming general chatbot quality.')
        if 'canonical' in report:
            info['canonical']=report['canonical']
        for key in ['original_requested_training_actual_optimizer_seconds','quality_repair_actual_optimizer_seconds','selection_rule','previous_report_sha256','source_weights_sha256','auxiliary_training_only_semantic_head']:
            if key in report:info[key]=report[key]
        info['training_corpus_file']='training_corpus.tsv'
        shutil.copyfile(args.corpus,model/'training_corpus.tsv')
        shutil.copyfile(args.report,model/'training-report.json')
    (model/'metadata.json').write_text(json.dumps(info,indent=2)+'\n')
    print(json.dumps({k:v for k,v in info.items() if k not in ['training','validation','independent_test','legacy_holdout']},indent=2))

if __name__=='__main__':main()
