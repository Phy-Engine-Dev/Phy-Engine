#!/usr/bin/env python3
"""Derive exact Q5 profile proofs without editing the sealed warm-start proof."""
from __future__ import annotations
import argparse,hashlib,json
from pathlib import Path

SEALED_SHA='969d8f35df9f68d44f5f541ff334ed615905d60a6fcfe23688b6d7a0db2661a3'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--output',type=Path,required=True)
    args,_=parser.parse_known_args()
    if args.output.exists():raise FileExistsError('Preserve prior proof receipts')
    reference=Path(__file__).resolve().with_name('prove_conditional_forward.py')
    assert sha(reference)==SEALED_SHA,'The sealed warm-start proof changed'
    source=reference.read_text()
    changes=[
        ("HARDWIRED/'conditional_round/train_conditional_warmstart.py'", "HARDWIRED/'conditional_round3/train_sequence_warmstart.py'"),
        ('for bits,fraction,multiplier in ((5,4,1),(6,5,2)):', "for profile in ('output_only','trust_region'):\n        bits,fraction,multiplier=6,5,2"),
        ('trainer.promoted_initial(initial,bits,fraction)', 'trainer.promoted_initial(initial)'),
        ('trainer.Network(promoted,3,bits,fraction)', 'trainer.Network(promoted,profile)'),
        ("HARDWIRED/'model_contract.py',CHAT/'finetune_context_torch.py',CHAT/'train_model_torch.py']",
         "HARDWIRED/'model_contract.py',CHAT/'finetune_context_torch.py',CHAT/'train_model_torch.py',\n               HARDWIRED/'conditional_round/train_conditional_warmstart.py',\n               HARDWIRED/'conditional_round3/resource_guard_sequence.py',\n               HARDWIRED/'conditional_round/resource_guard_conditional.py',\n               HARDWIRED/'distillation/resource_guard.py',\n               HARDWIRED/'verification/prove_conditional_forward.py']"),
        ('profiles.append(dict(weight_bits=bits', 'profiles.append(dict(profile=profile,weight_bits=bits'),
        ("scope='Exact initial equivalence and full-range conditional QAT forward; no optimizer work or quality-improvement claim'",
         "scope='Both sequence-training profiles: exact initial equality and full-range Q5/Q6 forward; no optimizer work or quality claim'"),
    ]
    for old,new in changes:
        assert source.count(old)==1,old
        source=source.replace(old,new,1)
    namespace={'__name__':'__main__','__file__':str(Path(__file__).resolve())}
    exec(compile(source,str(reference),'exec'),namespace)
    assert sha(reference)==SEALED_SHA
    report=json.loads(args.output.read_text())
    assert report['passed'] and {p['profile'] for p in report['profiles']}=={'output_only','trust_region'}
    assert all(p['weight_bits']==6 and p['weight_fraction_bits']==5 for p in report['profiles'])
    import torch
    report['cuda_version']=torch.version.cuda
    if report['device'].startswith('cuda'):
        properties=torch.cuda.get_device_properties(torch.device(report['device']))
        report['gpu']=properties.name;report['gpu_uuid']=str(properties.uuid)
    report['unmodified_forward_reference']=dict(path=str(reference),sha256=SEALED_SHA,
        executed_source_sha256=hashlib.sha256(source.encode()).hexdigest(),
        exact_transformations=[dict(old=old,new=new) for old,new in changes],
        unchanged='Integer reference arithmetic, all30 previous tokens/all64positions, full-range signed coefficients, half rounding/saturation, encoder and natural replies')
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(sequence_forward_passed=True,sealed_reference_unchanged=True,output=str(args.output))))


if __name__=='__main__':main()
