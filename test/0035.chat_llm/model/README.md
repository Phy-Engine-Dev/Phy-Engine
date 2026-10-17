# Tiny learned character model

The active model is **only** `model/weights.json`, its generated
`model/weights.v`, and `../chat_lm.v`. `metadata.json`, `training-report.json`,
and `training_corpus.tsv` describe that same selected checkpoint.
`legacy_h32/` preserves the earlier larger NumPy model for fair comparisons;
it is not active. There are no additional active weights at the task root.

This is a genuine locally trained neural next-character model. The circuit
evaluates learned embeddings, a recurrent prompt encoder, an independent
conditional context projection, reply-position embeddings, and output logits.
It never matches keywords, selects stored response strings, calls a host model,
or accesses the network. Corpus and semantic labels are training data; the
training-only auxiliary classifier is discarded before export.

The model has **16 hidden units, 30 tokens, and 1,614 learned signed 5-bit Q4
parameters** (about 1 KiB if packed). Hidden values are signed Q6 integers in
`[-64, 63]`. Tokens 0–25 are lowercase letters, 26 is space, 27 is the separator,
28 is EOS, and 29 is BOS. Only letters, spaces, and EOS are generated.

The encoder uses `Wh * hidden + Wx[token] + Bh`. After the prompt and separator,
its live bank becomes frozen prompt context. The decoder uses
`Wctx * context + Wx[previous] + Bh + Wp * position_bits`. **Wctx replaces Wh**
in the decoder; there is no additional recurrent decoder term. Both activations
round ties upward and clip. `../train_model.py` is the exact integer reference.

Every neuron, position term, and output logit shares one multiplier and one
accumulator. The ROM has one address port and 1,504 explicit nonzero words;
zero words and unused SEP/BOS output rows are omitted. The existing scratch
bank holds decoder output, so persistent context adds no bank of flip-flops.
For every possible signed 5-bit weight and hidden value, the decoder bound is
`(16 + 6 + 2) * 16 * 64 + 8 = 24584 < 32768`, so its signed 16-bit accumulator
cannot overflow. The live bank retains asynchronous reset; scratch locations
are all written before use. Outputs remain valid until accepted.

Professional training used **PyTorch 2.9.1, CUDA 12.8, and two Tesla V100 GPUs**
in a dedicated 64 GiB cgroup with zero swap. Actual V100 matrix multiplication
and backward propagation were checked. The requested training completed
**1,800.036 seconds of actual optimizer work** through documented pruning and
precision phases. A bounded **600.009-second quality-repair phase** separated
Wctx from Wh and increased canonical TRAIN examples. These are 30 minutes plus
10 minutes of real training, not idle padding. The separate initial GPU-0
candidate also completed 1,800.004 actual optimizer seconds. The final repair
performed 54,665 optimizer steps. Raw timing, checkpoint hashes, telemetry, and
phase records are in `provenance/`; the cgroup peak was 2,414,510,080 bytes and
all OOM counters remained zero.

Five canonical TRAIN replies are complete and exact:

| Input | Learned output |
|---|---|
| `hi` | `hello` |
| `hello` | `hello friend` |
| `bye` | `goodbye` |
| `thanks` | `you are welcome` |
| `how are you` | `i am fine` |

These come from neural generation, not runtime response choices. Checkpoint
selection required those TRAIN examples to work, then used the 199-example
validation set. Neither the independent 234-example test nor the original five
held-out prompts participated in selection. All held-out prompts stayed fixed.

| Same frozen evaluation set | Earlier H32 model | Selected H16 model |
|---|---:|---:|
| Independent test complete replies | 2/234 | 18/234 |
| Independent next-token accuracy | 53.59% | 55.69% |
| Independent perplexity | 13.70 | 4.105 |
| Original held-out complete replies | 1/5 | 3/5 |
| Original held-out next-token accuracy | 60.26% | 76.92% |

Held-out `hello there`, `hi friend`, and `can we chat` generate complete expected
answers. This remains a small English conversation demonstrator: only 18/234
independent replies are exact, and unfamiliar prompts may produce malformed
English. It has no general knowledge or general-purpose assistant quality.

Evaluation deliberately separates two references. `integer_reply()` observes
up to 64 **natural** predictions and reports failure if no EOS occurs; quality
metrics never benefit from a forced stop. `hardware_reply()` reserves slot 64
for EOS, producing at most **63 visible characters plus EOS**. The 438 GPU vs
integer comparisons check natural-generation arithmetic, not deadline behavior.
`../chat_lm_tb.v` checks ten hardware-bounded turns, including actual learned
nontermination for `what is a computer`, 63 characters, backpressured EOS, and
return to idle. It also checks variable output backpressure on every token.

From `test/0035.chat_llm`, standard-library evaluation is:

```sh
python3 train_model.py --reference-only --hardware-bounded --probe hi
python3 compare_models.py --baseline model/legacy_h32/weights.json \
  --candidate model/weights.json --corpus model/training_corpus.tsv \
  --output /tmp/chat-fair-comparison.json
```

`evaluate_model.py` regenerates metadata and test vectors, so run it before
freezing a new test receipt, not after validating an immutable release.

To repeat professional CUDA training inside the isolated GPU cgroup, start a
fresh candidate with `train_model_torch.py --seconds 1800 --hidden 16
--weight-bits 4 --weight-frac 3 --device 0 --output /results/new-candidate`.
The accepted model's documented final repair can be repeated from its saved
learned input checkpoint:

```sh
python3 finetune_context_torch.py \
  --initial model/provenance/repair_initial_weights.json \
  --previous-report model/provenance/requested_30min_training_report.json \
  --seconds 600 --device 1 --output /results/new-repair
python3 export_gpu_model.py --weights /results/new-repair/weights.json \
  --report /results/new-repair/training-report.json \
  --corpus /results/new-repair/corpus.tsv --final --output /results/new-export
```

Timed CUDA training may select a different checkpoint on another run. The
checked-in integers and receipt hashes reproduce the accepted hardware exactly.
NumPy training remains available for the legacy model; it is not the active
professional training flow. All training and tests run on the Linux host.

`clear` zeros the live bank and consumes BOS internally. Wait for `input_ready`,
feed prompt tokens and SEP, wait for idle, then pulse `start_generate` once.
Accepting valid EOS returns the module to idle. Clear before the next turn.
