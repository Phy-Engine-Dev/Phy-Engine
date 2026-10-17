#!/usr/bin/env python3
"""Replay complete manual SAV; bind every auto element/wire and native clock bridge."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from linux_resource import require_shared16
from run_rtl import check_oracle

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def status(p):
    value=json.loads(Path(p).read_text())['Experiment']['StatusSave']
    return json.loads(value) if isinstance(value,str) else value
def canonical(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':'))

def bind_automatic(manual,automatic):
    m,a=status(manual),status(automatic)
    me={e['Identifier']:e for e in m['Elements']};ae={e['Identifier']:e for e in a['Elements']}
    assert len(me)==len(m['Elements']) and len(ae)==len(a['Elements'])
    clk=[e for e in me.values() if e['ModelID']=='Logic Input' and e.get('Label')=='clk']
    assert len(clk)==1;old=clk[0]['Identifier']
    assert set(me)-set(ae)=={old}
    added=[ae[i] for i in set(ae)-set(me)]
    assert Counter(e['ModelID'] for e in added)==Counter(['Square Source','Ground Component','Yes Gate'])
    source,ground,gate=[next(e for e in added if e['ModelID']==model) for model in ('Square Source','Ground Component','Yes Gate')]
    assert source['Properties']=={'电压':1.5,'内阻':.5,'频率':20000,'偏移':1.5,'占空比':.5,'锁定':1}
    assert ground['Properties']=={'锁定':1}
    assert gate['Properties']=={'高电平':2.5,'低电平':.5,'最大电流':.1,'锁定':1}
    for identifier in set(me)&set(ae):assert me[identifier]==ae[identifier],identifier
    assert {k:v for k,v in m.items() if k not in ('Elements','Wires')}=={k:v for k,v in a.items() if k not in ('Elements','Wires')}
    expected=[];changed=0
    for original in m['Wires']:
        wire=dict(original)
        for end in ('Source','Target'):
            if wire[end]==old:
                assert wire[end+'Pin']==0
                wire[end]=gate['Identifier'];wire[end+'Pin']=1;changed+=1
        expected.append(wire)
    assert changed>0
    for s,sp,t,tp in ((source['Identifier'],0,gate['Identifier'],0),(source['Identifier'],1,ground['Identifier'],0)):
        expected.append(dict(Source=s,SourcePin=sp,Target=t,TargetPin=tp,ColorName='蓝色导线'))
    assert Counter(map(canonical,expected))==Counter(map(canonical,a['Wires']))
    assert len(ae)==len(me)+2 and len(a['Wires'])==len(m['Wires'])+2
    return dict(passed=True,manual_sha256=sha(manual),automatic_sha256=sha(automatic),
                manual_elements=len(me),automatic_elements=len(ae),unchanged_elements_compared=len(me)-1,
                original_wires_compared=len(m['Wires']),changed_clock_endpoints=changed,new_clock_wires=2,
                all_other_elements_and_wires_identical=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner',type=Path,required=True)
    parser.add_argument('--oracle',type=Path,required=True)
    parser.add_argument('--saves',type=Path,required=True,help='Directory with export-summary.json and manual/auto SAV files')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--rtl-summary',type=Path,required=True)
    parser.add_argument('--bridge-runner',type=Path)
    parser.add_argument('--limit',type=int,default=4999)
    parser.add_argument('--timeout',type=int,default=3600)
    args=parser.parse_args()
    begin=require_shared16();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    export_summary=args.saves/'export-summary.json'
    exported=json.loads(export_summary.read_text());rtl=json.loads(args.rtl_summary.read_text())
    assert exported['passed'] and rtl['passed'] and rtl['forced_cap_fixture']['passed']
    assert rtl['oracle_sha256']==sha(args.oracle)
    assert rtl['weights_sha256']==exported['model_weights_sha256']
    assert rtl['core_timing']['generate_to_valid_cycles']<426
    # Require same actual current sources and exact recorded synthesis source set.
    source=HERE.parent;repo=source.parents[1]
    expected={'tiny_top.v','byte_input.v','byte_terminal.v','tiny_core.v','model/weights.v'}
    assert {Path(p).relative_to(Path('test/0037.chat_ultratiny')).as_posix() for p in exported['hdl_sources_sha256']}==expected
    for relative,value in exported['hdl_sources_sha256'].items():
        path=repo/relative
        assert sha(path)==value
        assert rtl['sources_sha256'][str(path.resolve())]==value
    assert sha(source/'model/weights.json')==rtl['weights_sha256']
    assert sha(source/'tiny_core.v')==rtl['core_sha256']
    assert sha(source/'model/weights.v')==rtl['rom_sha256']
    # Check each independently executed verification file still matches the RTL seal.
    for path,value in rtl['sources_sha256'].items():assert sha(path)==value,('RTL seal source drift',path)
    oracle=check_oracle(args.oracle,rtl['predictions'])
    files=[Path(__file__),HERE/'run_rtl.py',args.runner,args.oracle,args.rtl_summary,export_summary]
    for entry in exported['exports']:
        files += [args.saves/entry['save'],args.saves/entry['automatic_save']]
    compiler=Path(exported['exports'][0]['command'][0])
    assert sha(compiler)==exported['binary_sha256'], 'compiler drift since export'
    files += [compiler,repo/'test/0035.chat_llm/saved_chat_sim.cpp']
    if args.bridge_runner:
        files += [args.bridge_runner,repo/'test/0035.chat_llm/clock_bridge.cpp']
    before={str(p.resolve()):sha(p) for p in files}
    bridge=None
    if args.bridge_runner:
        ran=subprocess.run([str(args.bridge_runner.resolve())],capture_output=True,text=True,timeout=30)
        assert ran.returncode==0,ran.stdout+ran.stderr
        bridge=json.loads(ran.stdout)
        assert bridge['passed'] and 20000 in bridge['frequencies_hz']
        assert bridge['known_threshold_samples']>0 and bridge['sequential_rising_edges']>0
        (out/'native-clock-bridge.json').write_text(json.dumps(bridge,indent=2)+'\n')
    native=[];bindings=[]
    for entry in exported['exports']:
        manual=args.saves/entry['save'];automatic=args.saves/entry['automatic_save']
        assert sha(manual)==entry['sha256'] and sha(automatic)==entry['automatic_sha256']
        m,a=status(manual),status(automatic)
        assert len(m['Elements'])==entry['elements']<=args.limit
        assert len(a['Elements'])==entry['automatic']['elements']<=args.limit
        assert len([e for e in m['Elements'] if e.get('Label')=='char_in[7:0]' and e['ModelID']=='8bit Input'])==1
        display=[e for e in m['Elements'] if (e.get('Label') or '').startswith('display_bytes[')]
        assert len(display)==16 and all(e['ModelID'] in ('Eight Bit Display','8bit Display') for e in display)
        binding=bind_automatic(manual,automatic);bindings.append(binding)
        report=out/(manual.stem+'-saved-report.json');started=time.monotonic()
        with (out/(manual.stem+'-saved.log')).open('w') as log:
            ran=subprocess.run([str(args.runner.resolve()),str(manual.resolve()),str(args.oracle.resolve()),str(report)],
                               stdout=log,stderr=subprocess.STDOUT,timeout=args.timeout,env=os.environ.copy())
        assert ran.returncode==0,('native full SAV failed',manual)
        replay=json.loads(report.read_text());assert replay['passed']
        assert replay['compared_phases']==oracle['phases']+oracle['snapshots']
        assert replay['display_snapshots']==oracle['snapshots']
        assert replay['physical_display_bit_checks']==oracle['display_bit_checks']
        assert replay['neural_output_stream']==oracle['neural_reply_stream']
        assert replay['complete_sav_elements']==len(m['Elements'])
        replay.update(save=str(manual.resolve()),save_sha256=sha(manual),seconds=round(time.monotonic()-started,3))
        native.append(replay)
        print(json.dumps(dict(passed=True,manual_elements=len(m['Elements']),automatic_elements=len(a['Elements']),phases=replay['compared_phases'])),flush=True)
    assert before=={p:sha(p) for p in before},'artifact drift'
    report=dict(passed=True,component_limit=args.limit,weights_sha256=rtl['weights_sha256'],core_sha256=rtl['core_sha256'],
        rom_sha256=rtl['rom_sha256'],compiler_sha256=exported['binary_sha256'],
        independent_rtl_summary_sha256=sha(args.rtl_summary),export_summary_sha256=sha(export_summary),
        runner_sha256=sha(args.runner),oracle_sha256=sha(args.oracle),behavioral_screen=oracle,
        core_timing=rtl['core_timing'],saved_hardware=native,automatic_binding=bindings,
        fresh_native_clock_bridge=bridge,automatic_clock_complete=bridge is not None,
        proof_scope='Complete manual digital SAV replay. Automatic SAV preserves every digital element and original wire, replacing only the clock driver. A fresh native clock bridge test is separate; no full automatic analog transient replay is claimed.',
        frozen_artifacts=before,resource_begin=begin,resource_final=require_shared16())
    (out/'chat-acceptance-summary.json').write_text(json.dumps(report,indent=2)+'\n')

if __name__=='__main__':main()
