#!/usr/bin/env python3
"""Small independent integer/QAT proof; synthetic backward, zero optimizer steps."""
import argparse
import hashlib
import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integer_reference import Model, NAMES

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    import torch
    parser = argparse.ArgumentParser()
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--device', choices=('cpu', 'cuda:0'), default='cpu')
    args = parser.parse_args()
    assert sys.platform == 'linux'
    spec = importlib.util.spec_from_file_location('tiny_training_under_test', ROOT / 'train.py')
    trainer = importlib.util.module_from_spec(spec); spec.loader.exec_module(trainer)
    # Framework has a cgroup namespace, so use the existing actual-host guard.
    resource_begin = trainer.shared_guard.training_memory_receipt()
    args.output.mkdir(parents=True, exist_ok=False)
    sources = [Path(__file__), ROOT / 'train.py', ROOT / 'reference.py',
               Path(__file__).with_name('integer_reference.py'),
               Path(trainer.corpus_source.__file__), Path(trainer.batching.__file__),
               Path(trainer.shared_guard.__file__)]
    hashes = {str(p.resolve()): sha(p) for p in sources}
    torch.set_num_threads(1)
    device = torch.device(args.device)
    gpu = None
    if device.type == 'cuda':
        prop = torch.cuda.get_device_properties(device)
        gpu = dict(name=prop.name, uuid=str(prop.uuid))
        assert 'V100' in prop.name
    weights = json.loads(args.weights.read_text()); reference = Model(weights)
    net = trainer.Network(4, weights).to(device)
    assert all(net.exported()[n] == weights[n] for n in NAMES)
    rng = random.Random(3701)
    contexts = [[rng.randrange(-64, 64) for _ in range(4)] for _ in range(1920)]
    contexts[:6] = [[-64]*4, [63]*4, [-64,63,-64,63], [0]*4, [-1]*4, [1]*4]
    context = torch.tensor(contexts, device=device, dtype=torch.float32) / 64
    previous = torch.tensor([i % 30 for i in range(1920)], device=device)
    positions = torch.tensor([i // 30 for i in range(1920)], device=device)
    actual = net.decode(context, previous, positions)
    wanted = torch.tensor([reference.decoder(c, i % 30, i // 30)
                           for i, c in enumerate(contexts)], device=device)
    assert torch.equal(actual * 64, wanted), '1920 decoder previous/position contexts'
    w = net.effective(True)
    logits = actual @ w[3] + w[4]
    wanted_scores = torch.tensor([reference.scores(row) for row in wanted.cpu().tolist()], device=device)
    assert torch.equal(logits * 256, wanted_scores), 'all30 full integer logits'
    tokens = torch.tensor([i % 30 for i in range(1920)], device=device)
    encoded = net.activate(context @ w[1] + w[0][tokens] + w[2], True)
    wanted_encoder = torch.tensor([reference.encoder(c, i % 30) for i,c in enumerate(contexts)], device=device)
    assert torch.equal(encoded * 64, wanted_encoder), 'encoder signed state/token'
    # All eight coefficient values and all128 signed hidden values.
    operands = torch.arange(-64,64,device=device,dtype=torch.float32)
    coefficients = torch.arange(-4,4,device=device,dtype=torch.float32)
    assert torch.equal((operands[:,None]/64)*(coefficients[None]/4)*256,
                       operands[:,None]*coefficients[None]), 'signed product scaling'
    raw = torch.arange(-4096,4096,device=device,dtype=torch.float32)
    wanted_clip = torch.floor((raw+2)/4).clamp(-64,63)
    assert torch.equal(net.activate(raw/256,True)*64,wanted_clip), 'all signed13 values including negative ties'
    prompts = ['', 'a', 'hi', 'abcdefgh', 'how are you', 'z'*48]
    lengths = torch.tensor([len(p) for p in prompts],device=device)
    x = torch.full((50,len(prompts)),29,device=device,dtype=torch.long)
    for b,p in enumerate(prompts):
        x[0,b]=29
        for t,ch in enumerate(p):x[t+1,b]='abcdefghijklmnopqrstuvwxyz '.index(ch)
        x[len(p)+1,b]=27
    features=net.encode(x,lengths,w,True)
    assert torch.equal(features*64,torch.tensor([reference.context(p) for p in prompts],device=device))
    # Synthetic full encoder+decoder backward; no optimizer exists in this proof.
    position_bits=torch.zeros((50,len(prompts),6),device=device)
    out,_=net(x,lengths,position_bits,True)
    loss=out.square().mean()+out[...,0].mean()
    loss.backward()
    for name in NAMES:
        gradient=getattr(net,name).grad
        assert gradient is not None and torch.isfinite(gradient).all(), ('finite gradient',name)
    assert sum(float(getattr(net,n).grad.abs().sum()) for n in NAMES)>0
    # Public reference must bind exact mathematical values including hardware cap.
    public=trainer.IntegerModel(weights)
    for prompt in prompts:
        prediction=public.generate(prompt)
        independent=reference.reply(prompt)
        assert prediction['hardware_tokens']==independent['tokens']
        assert prediction['hardware_text']==independent['text']
    assert {str(p.resolve()):sha(p) for p in sources}==hashes, 'source drift'
    report=dict(passed=True,device=args.device,gpu=gpu,torch=torch.__version__,cuda=torch.version.cuda,
        sources_sha256=hashes,weights_sha256=sha(args.weights),coefficient_count=330,
        decoder_cases=1920,decoder_hidden_checks=7680,all_logit_checks=57600,
        encoder_hidden_checks=7680,signed_products=1024,activation_values=8192,
        mixed_prompt_lengths=[len(p) for p in prompts],finite_full_encoder_backward=True,
        optimizer_steps=0,resource_begin=resource_begin,
        resource_final=trainer.shared_guard.training_memory_receipt())
    (args.output/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))

if __name__=='__main__': main()
