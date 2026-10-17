#!/usr/bin/env python3
"""Bind an automatic SAV to a replayed digital network and native clock bridge."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def status(path):
    document = json.loads(path.read_text())
    return json.loads(document['Experiment']['StatusSave'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manual', type=Path, required=True)
    parser.add_argument('--automatic', type=Path, required=True)
    parser.add_argument('--native-acceptance', type=Path, required=True)
    parser.add_argument('--bridge-runner', type=Path, required=True)
    parser.add_argument('--bridge-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    assert not out.exists(), 'Preserve all earlier binding receipts'
    files = [args.manual, args.automatic, args.native_acceptance, args.bridge_runner,
             args.bridge_source, Path(__file__).resolve()]
    before = {str(p.resolve()):sha(p) for p in files}
    manual, automatic = status(args.manual), status(args.automatic)
    me = {e['Identifier']:e for e in manual['Elements']}
    ae = {e['Identifier']:e for e in automatic['Elements']}
    assert len(me) == len(manual['Elements']) and len(ae) == len(automatic['Elements'])
    clock = [e for e in me.values() if e['ModelID']=='Logic Input' and e.get('Label')=='clk']
    assert len(clock)==1
    clock_id=clock[0]['Identifier']
    assert set(me)-set(ae)=={clock_id}
    extra = [ae[i] for i in set(ae)-set(me)]
    assert len(extra)==3 and Counter(e['ModelID'] for e in extra)==Counter(
        ['Square Source','Ground Component','Yes Gate'])
    source, ground, gate = [next(e for e in extra if e['ModelID']==model) for model in
                           ('Square Source','Ground Component','Yes Gate')]
    assert source['Properties']=={'电压':1.5,'内阻':0.5,'频率':20000,'偏移':1.5,'占空比':0.5,'锁定':1}
    assert ground['Properties']=={'锁定':1}
    assert gate['Properties']=={'高电平':2.5,'低电平':0.5,'最大电流':0.1,'锁定':1}
    unchanged = set(me)&set(ae)
    for identifier in unchanged:
        assert me[identifier]==ae[identifier], identifier
    assert {k:v for k,v in manual.items() if k not in ('Elements','Wires')}=={
        k:v for k,v in automatic.items() if k not in ('Elements','Wires')}
    expected=[]
    changed_endpoints=0
    for original in manual['Wires']:
        wire=dict(original)
        for endpoint in ('Source','Target'):
            if wire[endpoint]==clock_id:
                assert wire[endpoint+'Pin']==0
                wire[endpoint]=gate['Identifier'];wire[endpoint+'Pin']=1
                changed_endpoints+=1
        expected.append(wire)
    assert changed_endpoints>0
    for a,ap,b,bp in ((source['Identifier'],0,gate['Identifier'],0),
                      (source['Identifier'],1,ground['Identifier'],0)):
        expected.append({'Source':a,'SourcePin':ap,'Target':b,'TargetPin':bp,'ColorName':'蓝色导线'})
    assert Counter(map(canonical,expected))==Counter(map(canonical,automatic['Wires']))
    assert len(ae)==len(me)+2 and len(automatic['Wires'])==len(manual['Wires'])+2
    acceptance=json.loads(args.native_acceptance.read_text())
    assert acceptance['passed']
    replay=next(r for r in acceptance['saved_hardware'] if r['save_sha256']==sha(args.manual))
    assert replay['passed'] and replay['complete_sav_elements']==len(me)
    ran=subprocess.run([str(args.bridge_runner.resolve())],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
    bridge=json.loads(ran.stdout)
    assert bridge['passed'] and 20000 in bridge['frequencies_hz']
    assert bridge['known_threshold_samples']>0 and bridge['sequential_rising_edges']>0
    assert before=={str(p.resolve()):sha(p) for p in files}
    out.parent.mkdir(parents=True,exist_ok=True)
    bridge_file=out.with_name(out.stem+'-native-clock-bridge.json')
    assert not bridge_file.exists()
    bridge_file.write_text(json.dumps(bridge,indent=2)+'\n')
    report={'passed':True,'manual_sha256':sha(args.manual),'automatic_sha256':sha(args.automatic),
            'manual_elements':len(me),'automatic_elements':len(ae),
            'unchanged_elements_compared':len(unchanged),'original_wires_compared':len(manual['Wires']),
            'changed_clock_endpoints':changed_endpoints,'new_clock_wires':2,
            'all_other_element_attributes_and_network_connections_identical':True,
            'native_manual_replayed_phases':replay['compared_phases'],
            'native_acceptance_sha256':sha(args.native_acceptance),
            'fresh_native_clock_bridge_sha256':sha(bridge_file),'sources_sha256':before,
            'proof_scope':'Complete digital network replay uses the manual SAV. The automatic SAV is independently proven to preserve that entire network and replace only its clock driver with the freshly tested native square/threshold/JK bridge. This is not a complete analog transient replay of the automatic neural circuit.'}
    out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
