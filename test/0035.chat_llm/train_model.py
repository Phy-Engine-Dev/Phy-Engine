#!/usr/bin/env python3
"""Train and export a small integer Elman character language model.

Training needs NumPy, inference/export do not. Run this on the Linux test host;
the checked-in model is reproducible from corpus.tsv, seed, and this script.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path

ALPHABET = "abcdefghijklmnopqrstuvwxyz "
SEP, EOS, BOS, VOCAB = 27, 28, 29, 30
SCALE = 64

def encode(text):
    return [ALPHABET.index(c) for c in text]

def decode(tokens):
    return "".join(ALPHABET[t] if t < len(ALPHABET) else "" for t in tokens)

def integer_step(weights, hidden, token, position=None):
    """Exact signed integer recurrence used by chat_lm.v (round ties upward)."""
    result = []
    for j in range(len(hidden)):
        acc = (weights["wx"][token][j] + weights["bh"][j]) * SCALE
        projection = weights["wc"] if position is not None and "wc" in weights else weights["wh"]
        acc += sum(projection[i][j] * hidden[i] for i in range(len(hidden)))
        if position is not None:
            acc += sum(weights["wp"][b][j] * SCALE for b in range(6) if (position >> b) & 1)
        frac = weights.get("weight_fraction_bits", 6)
        result.append(max(-64, min(63, (acc + (1 << (frac-1))) >> frac)))
    return result

def integer_reply(weights, prompt, max_tokens=64):
    """Natural greedy generation, without imposing the hardware EOS deadline.

    max_tokens limits observation. If no natural EOS is predicted in that many
    steps, the result retains all visible predictions and terminated=False.
    Training and held-out metrics deliberately use this natural-generation form.
    """
    hidden = [0] * weights["hidden"]
    for token in [BOS] + encode(prompt) + [SEP]:
        hidden = integer_step(weights, hidden, token)
    conditional = weights.get("decoder") == "conditional_previous_character_and_reply_position"
    context = hidden[:]
    previous = SEP
    tokens = []
    for position in range(max_tokens):
        if conditional:
            hidden = integer_step(weights, context, previous, position)
        scores = [weights["bo"][j] * SCALE + sum(weights["wo"][i][j] * hidden[i]
                   for i in range(len(hidden))) for j in range(VOCAB)]
        # Context-only SEP/BOS are excluded from the visible decoder vocabulary.
        token = max(list(range(27)) + [EOS], key=lambda j: scores[j])
        if token == EOS:
            return {"text": decode(tokens), "tokens": tokens + [EOS], "terminated": True}
        tokens.append(token)
        if conditional:
            previous = token
        else:
            hidden = integer_step(weights, hidden, token)
    return {"text": decode(tokens), "tokens": tokens, "terminated": False}

def hardware_reply(weights, prompt, max_tokens=64):
    """Exact RTL output stream: at most max_tokens-1 visible tokens, then EOS.

    The final output slot is reserved for EOS. Even a nonterminating learned
    trajectory therefore emits a valid, backpressured EOS and returns to idle.
    This deadline does not improve the natural-generation evaluation metrics.
    """
    if max_tokens < 1:
        raise ValueError("the hardware token budget includes an EOS slot")
    natural = integer_reply(weights, prompt, max_tokens=max_tokens)
    if natural["terminated"]:
        return {**natural, "forced_by_length": False, "natural_terminated": True}
    tokens = natural["tokens"][:max_tokens-1] + [EOS]
    return {"text": decode(tokens[:-1]), "tokens": tokens, "terminated": True,
            "forced_by_length": True, "natural_terminated": False}

def export_verilog(weights, directory):
    """Single addressed ROM: Wx, Wh, hidden bias, Wo, then output bias."""
    h = weights["hidden"]
    values = ([weights["wx"][t][j] for t in range(VOCAB) for j in range(h)] +
              [weights["wh"][i][j] for j in range(h) for i in range(h)] +
              weights["bh"] +
              [weights["wo"][i][j] for j in range(VOCAB) for i in range(h)] + weights["bo"] +
              ([weights["wp"][b][j] for j in range(h) for b in range(6)] if "wp" in weights else []) +
              ([weights["wc"][i][j] for j in range(h) for i in range(h)] if "wc" in weights else []))
    width = (len(values) - 1).bit_length()
    bits = weights.get("weight_bits", 8)
    frac = weights.get("weight_fraction_bits", 6)
    lines = ["// Generated learned weights; signed Q%d in %d bits. See metadata.json." % (frac, bits),
             "module chat_lm_weights(input wire [%d:0] address, output reg signed [%d:0] value);" % (width - 1, bits - 1),
             "always @* begin", "  case (address)"]
    # Context controls have no output logits. Omit their unreachable decoder
    # ROM rows and all zero words; the default supplies zero without gate trees.
    wo_base = VOCAB * h + h * h + h
    dead = {wo_base + t * h + i for t in [SEP, BOS] for i in range(h)}
    dead.update([wo_base + VOCAB * h + SEP, wo_base + VOCAB * h + BOS])
    for address, value in enumerate(values):
        if address in dead or value == 0:
            continue
        lit = ("-%d'sd%d" % (bits, -value)) if value < 0 else ("%d'sd%d" % (bits, value))
        lines.append("    %d'd%d: value = %s;" % (width, address, lit))
    lines += ["    default: value = %d'sd0;" % bits, "  endcase", "end", "endmodule", ""]
    (directory / "weights.v").write_text("\n".join(lines))
    return values

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, default=5000)
    parser.add_argument("--hidden", type=int, default=32)
    parser.add_argument("--seed", type=int, default=1935)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "model")
    parser.add_argument("--probe", action="append", default=[])
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--hardware-bounded", action="store_true", help="reserve the final output slot for the RTL EOS deadline")
    args = parser.parse_args()
    out = args.output
    if args.reference_only:
        weights = json.loads((out / "weights.json").read_text())
        reference = hardware_reply if args.hardware_bounded else integer_reply
        print(json.dumps({p: reference(weights, p) for p in args.probe}, indent=2))
        return
    import numpy as np
    rng = np.random.default_rng(args.seed)
    corpus_path = Path(__file__).parent / "model" / "corpus.tsv"
    rows = [line.split("\t") for line in corpus_path.read_text().splitlines() if line and not line.startswith("#")]
    examples = [(prompt, reply) for split, prompt, reply in rows if split == "train"]
    held_out = [(prompt, reply) for split, prompt, reply in rows if split == "heldout"]
    sequences = [[BOS] + encode(p) + [SEP] + encode(r) + [EOS] for p, r in examples]
    length, batch, h = max(map(len, sequences)) - 1, len(sequences), args.hidden
    inputs = np.zeros((length, batch), dtype=np.int64)
    targets = np.zeros((length, batch), dtype=np.int64)
    masks = np.zeros((length, batch))
    for b, (seq, (prompt, _)) in enumerate(zip(sequences, examples)):
        for t in range(len(seq) - 1):
            inputs[t, b], targets[t, b] = seq[t], seq[t + 1]
            masks[t, b] = float(t >= len(prompt) + 1)
    normalizer = masks.sum()
    parameters = {"wx": rng.normal(0, .22, (VOCAB, h)),
                  "wh": rng.normal(0, .18, (h, h)),
                  "bh": np.zeros(h), "wo": rng.normal(0, .22, (h, VOCAB)),
                  "bo": np.zeros(VOCAB)}
    first = {k: np.zeros_like(v) for k, v in parameters.items()}
    second = {k: np.zeros_like(v) for k, v in parameters.items()}
    history = []
    best = None
    best_metric = (-1, -float("inf"))
    for step in range(1, args.steps + 1):
        quantized = step > min(900, args.steps // 3)
        used = {k: np.floor(v * SCALE + .5) / SCALE if quantized else v for k, v in parameters.items()}
        states = [np.zeros((batch, h))]
        preacts, dlogits = [], []
        loss = 0.
        for t in range(length):
            pre = states[-1] @ used["wh"] + used["wx"][inputs[t]] + used["bh"]
            state = np.clip(pre, -1., 63. / 64.)
            if quantized:
                state = np.floor(state * SCALE + .5) / SCALE
            logits = state @ used["wo"] + used["bo"]
            logits -= logits.max(axis=1, keepdims=True)
            probs = np.exp(logits)
            probs /= probs.sum(axis=1, keepdims=True)
            loss -= (np.log(probs[np.arange(batch), targets[t]] + 1.e-30) * masks[t]).sum() / normalizer
            grad = probs
            grad[np.arange(batch), targets[t]] -= 1
            grad *= masks[t, :, None] / normalizer
            states.append(state)
            preacts.append(pre)
            dlogits.append(grad)
        gradients = {k: np.zeros_like(v) for k, v in parameters.items()}
        dh = np.zeros((batch, h))
        for t in range(length - 1, -1, -1):
            gradients["wo"] += states[t + 1].T @ dlogits[t]
            gradients["bo"] += dlogits[t].sum(axis=0)
            dh = (dh + dlogits[t] @ used["wo"].T) * ((preacts[t] > -1.) & (preacts[t] < 63. / 64.))
            gradients["wh"] += states[t].T @ dh
            gradients["bh"] += dh.sum(axis=0)
            np.add.at(gradients["wx"], inputs[t], dh)
            dh = dh @ used["wh"].T
        norm = math.sqrt(sum(float((g * g).sum()) for g in gradients.values()))
        rate = .007 * (.5 if step > args.steps * .75 else 1.)
        for key in parameters:
            grad = gradients[key] * min(1., 1. / max(norm, 1.e-20))
            first[key] = .9 * first[key] + .1 * grad
            second[key] = .999 * second[key] + .001 * grad * grad
            parameters[key] -= rate * (first[key] / (1 - .9 ** step)) / (np.sqrt(second[key] / (1 - .999 ** step)) + 1.e-8)
            parameters[key] = np.clip(parameters[key], -2., 127. / 64.)
        if step % 100 == 0 or step == args.steps:
            snapshot = {key: np.clip(np.floor(value * SCALE + .5), -128, 127).astype(int).tolist() for key, value in parameters.items()}
            snapshot["hidden"] = h
            exact = sum(integer_reply(snapshot, prompt)["text"] == reply and integer_reply(snapshot, prompt)["terminated"] for prompt, reply in examples)
            metric = (exact, -loss)
            if metric > best_metric:
                best_metric, best = metric, snapshot
            entry = {"step": step, "loss": round(float(loss), 7), "training_exact_replies": exact, "training_examples": batch, "quantization_aware": quantized}
            history.append(entry)
            print(json.dumps(entry), flush=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "weights.json").write_text(json.dumps(best, indent=2) + "\n")
    values = export_verilog(best, out)
    training_probes = {prompt: {"expected": reply, **integer_reply(best, prompt)} for prompt, reply in examples}
    heldout_probes = {prompt: {"expected": reply, **integer_reply(best, prompt)} for prompt, reply in held_out}
    integer_checks = 0
    for _ in range(100):
        hi = [0] * h
        hf = np.zeros(h)
        for token in rng.integers(0, VOCAB, 12):
            hi = integer_step(best, hi, int(token))
            pre = hf @ (np.array(best["wh"]) / SCALE) + np.array(best["wx"])[token] / SCALE + np.array(best["bh"]) / SCALE
            hf = np.floor(np.clip(pre, -1., 63. / 64.) * SCALE + .5) / SCALE
            assert hi == (hf * SCALE).astype(int).tolist()
            integer_checks += h
    def teacher_forced_metrics(probes):
        correct = total = 0
        nll = 0.
        for prompt, reply in probes:
            hidden = [0] * h
            for token in [BOS] + encode(prompt) + [SEP]:
                hidden = integer_step(best, hidden, token)
            for target in encode(reply) + [EOS]:
                scores = np.array([best["bo"][j] * SCALE + sum(best["wo"][i][j] * hidden[i] for i in range(h)) for j in range(VOCAB)]) / (SCALE * SCALE)
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                nll -= math.log(max(float(probs[target]), 1.e-30))
                correct += int(np.argmax(scores) == target)
                total += 1
                hidden = integer_step(best, hidden, target)
        return {"next_token_correct": correct, "next_token_total": total, "next_token_accuracy": correct / total,
                "mean_negative_log_likelihood": nll / total, "perplexity": math.exp(nll / total)}
    metadata = {"architecture": "quantized clipped Elman character recurrent language model", "hidden": h, "vocabulary": VOCAB,
                "alphabet": ALPHABET, "tokens": {"separator": SEP, "eos": EOS, "bos": BOS}, "scale": SCALE,
                "seed": args.seed, "steps": args.steps, "selected_training_exact_replies": best_metric[0],
                "training_examples": len(examples), "heldout_examples": len(held_out), "learned_parameters": len(values),
                "nonzero_parameters": sum(v != 0 for v in values), "weight_bits": 8,
                "corpus_sha256": hashlib.sha256(corpus_path.read_bytes()).hexdigest(), "history": history,
                "integer_reference_activation_checks": integer_checks,
                "quantized_training_metrics": teacher_forced_metrics(examples), "quantized_heldout_metrics": teacher_forced_metrics(held_out),
                "training_probes": training_probes, "heldout_probes": heldout_probes,
                "limitations": "Tiny educational character model trained on a small English dialogue corpus; no general knowledge, external inference, lookup-table replies, or full chatbot quality."}
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps({"selected": best_metric[0], "examples": batch, "hidden": h, "parameters": len(values), "heldout": heldout_probes}, indent=2))

if __name__ == "__main__":
    main()
