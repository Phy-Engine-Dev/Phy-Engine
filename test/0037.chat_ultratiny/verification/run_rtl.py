#!/usr/bin/env python3
"""Independent H4 neural math, protocol and public byte/display RTL acceptance."""
import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from linux_resource import require_shared16
from integer_reference import Model, NAMES
from terminal_reference import ByteTerminalReference

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def check_oracle(path, predictions):
    reference = ByteTerminalReference()
    inputs = {}; clock = 0; stream = []; replies = []; snapshots = 0; phases = 0
    for line in path.read_text().splitlines():
        record = json.loads(line); inputs.update(record['inputs'])
        outputs = record['outputs']
        if not inputs.get('rst_n', 0): reference = ByteTerminalReference()
        elif not clock and inputs.get('clk', 0) and outputs.get('tx_valid'):
            char = outputs['tx_char']; reference.accept(char); stream.append(char)
            if outputs['tx_reply']: replies.append(char)
        clock = inputs.get('clk', 0)
        if 'display_hex' in record:
            reference.scroll(record['scroll_delta'])
            assert int(record['display_hex'], 16) == reference.display_integer(), record['stage']
            assert record['terminal_bytes'] == len(stream)
            snapshots += 1
        if record['inputs']: phases += 1
    expected = 'u ' + ''.join(p['prompt'].lower()+'\na '+p['text']+'\nu ' for p in predictions)
    expected_replies = ''.join(p['text'] for p in predictions)
    expected += 'u '
    assert bytes(stream).decode('ascii') == expected, 'whole public terminal stream'
    assert bytes(replies).decode('ascii') == expected_replies, 'neural character stream'
    assert snapshots >= 9 and phases > 10
    return dict(passed=True, phases=phases, snapshots=snapshots, geometry=dict(columns=8,visible_lines=2,history_lines=4),
                accepted_terminal_bytes=len(stream), reply_bytes=len(replies),
                terminal_stream=expected, neural_reply_stream=expected_replies,
                display_bit_checks=snapshots*128, scroll_events=4)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--iverilog-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--no-cap-fixture', action='store_true', help='development only; final acceptance requires cap fixture')
    args=parser.parse_args()
    resource_begin=require_shared16()
    source=args.repo.resolve()/'test/0037.chat_ultratiny'
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    files=[source/n for n in ('tiny_top.v','byte_input.v','byte_terminal.v','tiny_core.v','model/weights.v','model/weights.json','generate_core.py','tiny_core.v.in','linux_resource.py')]
    files += list(HERE.glob('*.py'))+list(HERE.glob('*.v'))
    before={str(p.resolve()):sha(p) for p in files}
    model=Model(source/'model/weights.json')
    words=model.rom_words();(out/'words.mem').write_text('\n'.join(f'{v&7:x}' for v in words)+'\n')
    rng=random.Random(3702);contexts=[[rng.randrange(-64,64) for _ in range(4)] for _ in range(1920)]
    contexts[:6]=[[-64]*4,[63]*4,[-64,63,-64,63],[0]*4,[-1]*4,[1]*4]
    (out/'contexts.mem').write_text('\n'.join(f'{v&127:02x}' for row in contexts for v in row)+'\n')
    decoded=[model.decoder(c,i%30,i//30) for i,c in enumerate(contexts)]
    (out/'decoder.mem').write_text('\n'.join(f'{v&127:02x}' for row in decoded for v in row)+'\n')
    prompts=['Hi','hello','a z','bye','how are you']
    predictions=[dict(prompt=p,**model.reply(p)) for p in prompts]
    def q(s): return json.dumps(s)
    (out/'tiny_top_vectors.vh').write_text('\n'.join(f'do_turn({q(p["prompt"])},{q(p["text"])},"turn_{i}",{13 if i%2 else 10});' for i,p in enumerate(predictions))+'\n')
    (out/'predictions.json').write_text(json.dumps(predictions,indent=2)+'\n')
    tool=args.iverilog_root.resolve();ivl=next((p for p in (tool/'lib/x86_64-linux-gnu/ivl',tool/'lib/ivl') if p.exists()),None)
    assert ivl and (tool/'bin/iverilog').exists() and (tool/'bin/vvp').exists()
    version=subprocess.run([str(tool/'bin/iverilog'),'-B',str(ivl),'-V'],text=True,capture_output=True,check=True).stdout
    suites=[]
    def run(name,dependency,include_source=source,data=out,timeout=180,label=None):
        label=name if label is None else label
        tb=HERE/f'{name}_tb.v';executable=out/f'{label}.vvp'
        command=[str(tool/'bin/iverilog'),'-B',str(ivl),'-g2012','-I',str(include_source),'-I',str(out),'-s',f'{name}_tb','-o',str(executable),str(tb),str(include_source/dependency)]
        compiled=subprocess.run(command,text=True,capture_output=True,timeout=60)
        (out/f'{label}-compile.log').write_text(compiled.stdout+compiled.stderr)
        assert compiled.returncode==0,(name,compiled.stderr)
        command=[str(tool/'bin/vvp'),str(executable),f'+DATA={data}',f'+ORACLE={out/"tiny-oracle.jsonl"}']
        tested=subprocess.run(command,text=True,capture_output=True,timeout=timeout)
        (out/f'{label}.log').write_text(tested.stdout+tested.stderr)
        assert tested.returncode==0 and f'{name.upper()}_PASS' in tested.stdout,(name,tested.stdout,tested.stderr)
        suites.append(dict(name=name,passed=True,log_sha256=sha(out/f'{label}.log'),testbench_sha256=sha(tb),observed=tested.stdout.strip()))
        return tested.stdout
    run('tiny_input','byte_input.v')
    run('tiny_terminal','byte_terminal.v')
    core_log=run('tiny_core','tiny_core.v',timeout=240)
    run('tiny_top','tiny_top.v',timeout=180)
    oracle=check_oracle(out/'tiny-oracle.jsonl',predictions)
    cap=None
    cap_log=None
    if not args.no_cap_fixture:
        cap_source=out/'cap-source';cap_weights=dict(model.w)
        def zeros(v):return [zeros(c) for c in v] if isinstance(v,list) else 0
        for n in NAMES:cap_weights[n]=zeros(cap_weights[n])
        path=out/'cap-weights.json';path.write_text(json.dumps(cap_weights,indent=2)+'\n')
        completed=subprocess.run([sys.executable,str(source/'generate_core.py'),'--weights',str(path),'--output',str(cap_source)],text=True,capture_output=True,timeout=30)
        (out/'cap-generation.log').write_text(completed.stdout+completed.stderr);assert completed.returncode==0
        cap_data=out/'cap-data';cap_data.mkdir()
        (cap_data/'words.mem').write_text('\n'.join('0' for _ in range(512))+'\n')
        (cap_data/'decoder.mem').write_text('\n'.join('00' for _ in range(7680))+'\n')
        (cap_data/'contexts.mem').write_bytes((out/'contexts.mem').read_bytes())
        # Same independent observer, actual generated zero-row circuit; tie chooses token0 until cap.
        original_suites=len(suites)
        cap_log=run('tiny_core','tiny_core.v',cap_source,cap_data,240,label='cap-core')
        (out/'cap-core.log').write_text(cap_log)
        suites[-1]['name']='tiny_core_forced_cap_and_tie'
        cap=dict(passed=True,weights_sha256=sha(path),core_sha256=sha(cap_source/'tiny_core.v'),
                 rom_sha256=sha(cap_source/'model/weights.v'),visible_tokens=63,eos_token=28,
                 tie_smallest_token=0,log_sha256=sha(out/'cap-core.log'))
    after={str(p.resolve()):sha(p) for p in files};assert before==after,'source/model drift'
    measured=re.search(r'encoder_cycles=(\d+) first_cycles=(\d+) steady_cycles=(-?\d+)',core_log)
    assert measured
    timing=dict(encoder_cycles=int(measured[1]),generate_to_valid_cycles=int(measured[2]),output_token_interval_cycles=int(measured[3]))
    # Natural immediate EOS has no subsequent interval; forced-cap fixture independently observes it.
    if timing['output_token_interval_cycles']<0:
        assert cap_log is not None, 'No actual steady output observation'
        cap_timing=re.search(r'encoder_cycles=(\d+) first_cycles=(\d+) steady_cycles=(-?\d+)',cap_log)
        assert cap_timing and int(cap_timing[3])>0
        timing['output_token_interval_cycles']=int(cap_timing[3])
        timing['steady_observation_scope']='independent forced-cap/tie fixture'
    else:
        timing['steady_observation_scope']='actual frozen model continuous generation'
    accept_measurement=re.search(r'accept_to_valid_cycles=(-?\d+)',core_log)
    if not accept_measurement or int(accept_measurement[1])<0:
        assert cap_log is not None
        accept_measurement=re.search(r'accept_to_valid_cycles=(-?\d+)',cap_log)
    assert accept_measurement and int(accept_measurement[1])>0
    timing['previous_accept_to_valid_cycles']=int(accept_measurement[1])
    assert timing['generate_to_valid_cycles']<426
    assert timing['output_token_interval_cycles']<426
    report=dict(passed=True,kind='Independent integer, RTL and physical-byte oracle; not SAV replay',
        sources_sha256=before,weights_sha256=sha(source/'model/weights.json'),
        core_sha256=sha(source/'tiny_core.v'),rom_sha256=sha(source/'model/weights.v'),
        suites=suites,core_timing=timing,predictions=predictions,forced_cap_fixture=cap,
        oracle=oracle,oracle_sha256=sha(out/'tiny-oracle.jsonl'),oracle_path=str(out/'tiny-oracle.jsonl'),
        tool_version=version,resource_begin=resource_begin,resource_final=require_shared16())
    (out/'summary.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))

if __name__=='__main__':main()
