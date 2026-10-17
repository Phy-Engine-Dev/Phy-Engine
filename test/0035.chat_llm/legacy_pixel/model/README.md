# Tiny learned character model

This is a real, locally trained neural next-character model. The Verilog circuit
evaluates learned weights, recurrent hidden state, and output logits. It does not
match keywords, select stored response strings, call a host model, or access the
network. `corpus.tsv` is training data, not a runtime response ROM.

The model is intentionally a small educational English chat demonstrator:
32 recurrent units, 30 tokens, and **3,006 learned signed 8-bit parameters**
(3,006 bytes before the hardware ROM is synthesized). Tokens 0–25 are lowercase
letters, 26 is space, 27 is the prompt/reply separator, 28 is EOS, and 29 is BOS.
The decoder emits letters, spaces, and EOS; BOS/SEP only provide context.

The recurrence is an Elman network with a clipped linear activation. Hidden
values are signed Q6 integers in `[-64, 63]`. Weights and biases are signed Q6.
For each neuron the circuit sums all recurrent products and the embedding/bias,
adds 32, shifts right by six, then clips. Output scores use a linear layer and
greedy argmax; equal scores choose the lowest token. The integer reference in
`../train_model.py` defines this arithmetic exactly.

One signed multiplier and accumulator are shared by every recurrent neuron and
every output logit. The weight ROM has one address port. Zero words and unused
SEP/BOS output rows are omitted. The scratch hidden bank needs no reset because
every location is written before it is committed; the live hidden bank retains
the specified asynchronous reset. The output holds its token until the terminal
accepts it. Context-only output logits are skipped, saving two logit passes per
generated character. A turn consumes at most 64 reply tokens including EOS, so a
poor prediction cannot keep the keyboard locked indefinitely.

Quantization-aware training used 71 original short dialogue pairs, seed 1935,
5,000 optimizer steps, and NumPy 2.5.4 on the Linux test host. The selected model
generates all **71/71 training replies exactly**, including EOS. Examples:

| Input | Learned output |
|---|---|
| `hi` | `hello` |
| `hello` | `hello friend` |
| `how are you` | `i am fine` |
| `who are you` | `i am a tiny language model` |
| `one plus one` | `two` |
| `thanks` | `you are welcome` |
| `bye` | `goodbye` |

These are generation results from the neural network, not hardcoded runtime
choices. This model has substantial memorization and limited generalization.
On five held-out paraphrases it produces **1/5 exact complete replies**;
`i feel tired` yields `you can take a rest`. Teacher-forced held-out next-token
accuracy is **47/78 (60.26%)**, perplexity 8.87. Other unseen prompts may produce
malformed English. It has no general knowledge and is not a general-purpose
assistant. Complete per-prompt outputs and training history are in
`metadata.json`; this limitation must remain visible when demonstrating it.

A 16-unit trial (1,262 parameters) managed only 5/71 exact training replies.
A 48-unit trial (5,262 parameters) learned 71/71 but failed all five held-out
exact replies. The 32-unit version was selected for its smaller circuit and
better measured behavior; increasing size alone did not improve the task.

Training requires NumPy; integer inference and evaluation require only Python's
standard library. Run training and tests in the existing Linux 64 GiB cgroup:

```sh
OPENBLAS_NUM_THREADS=1 python3 train_model.py --hidden 32 --steps 5000
python3 evaluate_model.py
python3 train_model.py --reference-only --probe hi --probe 'how are you'
```

`evaluate_model.py` evaluates the stored integers and regenerates the ROM and
independent test vectors. `../chat_lm_tb.v` checks nine complete generations,
including held-out prompts, against those vectors and exercises variable output
backpressure. The module defaults to the trained 32 units; changing its HIDDEN
parameter also requires retraining/exporting matching weights.

`clear` zeros the live hidden state and internally consumes BOS. Wait for
`input_ready`, then submit prompt tokens and SEP through `input_valid`. After
the SEP completes, pulse `start_generate` for one clock while idle. The model
emits EOS as an ordinary valid token; accepting it returns the module to idle.
Clear again for the next independent turn.
