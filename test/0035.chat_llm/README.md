# Tiny neural chat in a PhysicsLab SAV

This test synthesizes the complete trained character model, input FIFO and
scrollable terminal into a self-contained PhysicsLab circuit. The final design
uses one real **8bit Input** for ASCII character codes and a grid of **32 Eight
Bit Displays**, eight columns by four rows. The circuit outputs ASCII bytes;
it contains no character font or pixel rasterizer. The source and proofs of the
earlier pixel-screen experiment remain in `legacy_pixel/`.

The exported circuit performs neural inference with learned integer weights.
It does not use a host inference service, keyword matching or stored response
strings. This is a small English demonstration model; measured generation and
held-out accuracy, including failures, are recorded with the selected weights.
See [the model description](model/README.md).

## Use the byte input

1. Load the selected `chat-byte-O4-automatic.sav`. Its native square source supplies
   the clock. Hold `rst_n` at zero briefly, then set it to one.
2. Set the `char_in[7:0]` input's decimal property to the ASCII value of one
   letter. Raise `char_commit`, then return it to zero before the next letter.
   Keep the input value stable before raising commit.
3. Submit ASCII **10** or **13** to end the question and generate a reply.
4. Use `scroll_up` and `scroll_down` as rising-edge controls to inspect history.
   Release a scroll switch before pressing it again.

For example, submit **104**, **105**, **10** for `hi` followed by Enter. Space
is **32**, lowercase letters are **97–122**, and uppercase **65–90** is
normalized to lowercase. Other byte values are rejected and light
`input_invalid`. The terminal alphabet is lowercase letters, space and a
replacement question mark. Each visible component displays the corresponding
ASCII byte, rather than a rendered letter.

The visible stream uses `u ` before the input and `a ` before the reply. Text
wraps after eight columns and scrolls upward as new lines arrive. Eight lines
are retained; the oldest line is overwritten when history fills. Manual
scrolling preserves the selected older viewport as output is appended, until
the retained history limit is reached.

`ready` means the four-character input FIFO has space. `busy` covers model work
and terminal updates. `input_overflow` reports a valid character submitted
while the FIFO is full; release commit and retry when ready. Both input error
flags remain lit until reset. A held commit switch produces one event, and
changing the byte while it remains high does not submit another character.

The automatic variant has a real Square Source, Ground Component and Yes Gate
threshold bridge. The manual variant retains a `clk` Logic Input for exact
replay tests. The native analog clock bridge is verified independently; full
neural/terminal equivalence is tested using the manual digital clock.

## Build and validate on Linux

Current offline teacher and both 30-minute PyTorch student trials run on SSH
Linux inside one shared 16 GiB memory limit with no swap. CPU synthesis and
physical replay use the separate existing 64 GiB/no-swap test cgroup. The two
selected V100 devices support training; the circuit itself has no GPU dependency.

```sh
cmake -S src -B build-embedded -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPHY_ENGINE_USE_LEVELDB=OFF \
  -DPHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS=ON \
  -DPHY_ENGINE_BUILD_CHAT_TESTS=ON \
  -DPHY_ENGINE_IVERILOG_TOOLS_ROOT=/path/to/iverilog/usr
cmake --build build-embedded --target verilog2plsav saved_chat_sim \
  chat_clock_bridge --parallel 2
ctest --test-dir build-embedded -R '^chat_' --output-on-failure
```

The registered checks are `chat_clock_bridge`, `chat_rtl`, `chat_export` and
`chat_saved`. RTL checks cover all 256 input bytes, FIFO bursts and overflow,
integer-model token equivalence with backpressure, terminal history/scrolling,
and complete chat turns. The independent Icarus oracle drives only character,
commit, reset, clock and scroll inputs. Saved-circuit replay reads exact
four-state outputs and compares all 256 visible bits at screen checkpoints.
The separate physical byte fixture checks every byte value and all pin orders.

```sh
python3 test/0035.chat_llm/export_chat.py \
  --binary build-embedded/verilog2plsav --repo . \
  --output build-embedded/chat-byte-final-exports --levels 1 4
```

The exporter measures actual saved elements, including all input/output and
automatic-clock components. The selected manual and automatic variants must
both fit the **10,000-element limit**. Baseline profiles and optimization
receipts are kept for comparison; the final deliverable selects a profile that
meets the limit. Geometry changes preserve every electrical model, identifier,
property and wire endpoint.

The current default exports **8856 elements with a manual clock** and
**8858 elements with the automatic clock**, including all controls and byte
displays. It preserves all accepted weights and shares exact Boolean bitplane
patterns in the coefficient ROM, saving 183 elements against the previous
9041-element release. Strict argmax remains fused into the final output MAC
edge; each reply token takes **878 clocks**.
The independent integer/ROM/clock proof and complete actual SAV replay passed.
The old 2026-10-13 core is archived at
`hardwired/archives/accepted-20261013/chat_lm.v`; its 9049/9051 counts and
9724/9726 O1 counts are historical measurements.

The verified faster alternate uses **9401 automatic elements** and **498 clocks
per token**, with two reusable signed multipliers, one paired coefficient ROM
and a fused constant output bias. This reduces the token interval by 43.3%
against 878 clocks. Enter-to-ready for `hi`, `hello`, and `bye` takes 3700, 7548,
and 4872 clocks; at nominal 20 kHz these are 0.185, 0.3774, and 0.2436 simulated
seconds. Both variants passed independent arithmetic/reset/backpressure proofs
and complete actual SAV replay. The fresh immutable bundle is
`/tmp/phy-engine-chat-byte-product-round2-20261014`; earlier bundles remain intact.

The latest H16 int5/Q4 and int6/Q5 conditional students completed 1800 actual
optimizer seconds each in parallel under the shared 16 GiB, no-swap cgroup.
Next-character validation accuracy rose from 59.00% to 61.58% and 64.93%, but
complete validation replies fell from 25/199 to 13/199 and 22/199. Both retained
the initialization as their best checkpoint. Frozen area eligibility preceded
opening the original test, legacy and teacher holdouts; all selected-model
metrics equal the accepted baseline. The current weights and expected replies
therefore remain unchanged. Training and selection receipts are under
`hardwired/conditional_round/receipts/20261014-16g`.

## Hardware optimization

- One multiplier and accumulator serve every recurrent/context product and
  output logit. More clocks replace duplicated arithmetic units.
- Narrow quantized weight ROM ports remove unused sign-extension logic; only
  reachable, nonzero words are emitted. BOS/SEP output logits are excluded.
- Exact bitplane pattern sharing compresses ROM logic. The faster alternate
  reads two adjacent coefficients from one paired address instead of duplicating
  the complete ROM for its second multiplier.
- Integer accumulator widths follow a proven bound rather than the old generic
  21-bit width. Rounding, clipping and greedy tie-breaking match the reference.
- The terminal stores five bits per letter/space, reconstructs ASCII with
  constant upper bits, and uses one write port per bank. Ordinary character
  updates occur on the acceptance edge; viewport changes use a shared redraw.
- Power-of-two column/history dimensions simplify addressing. The final
  eight-column, four-row terminal measures 3762 elements at O1 and 3669 at O4,
  including its 32 byte displays.
- Embedded Yosys/ABC selects the complete physically mapped cost. The final
  count and every source/runtime hash are recorded in the release receipts.

The final model's training report distinguishes the requested 30 minutes of
actual optimizer time from any additional bounded quality-repair phase.
Validation and independent test prompts remain separate from training. The
final report includes comparable baseline metrics and literal generated
replies, rather than describing teacher-forced token accuracy as chat success.

## Measured model quality

Two V100 GPUs trained parallel quantized candidates for 30 minutes of actual
optimizer time each. The selected 16-unit, signed 5-bit model received a
separate bounded 10-minute context-decoder fine-tune. Its encoder and decoder
share the arithmetic unit and existing hidden-state banks; the exported model
contains 1614 learned parameters, including an independent context projection.

The same integer evaluator and unchanged held-out prompts compare the previous
32-unit model with the selected model:

| Independent measure | Previous model | Selected model |
|---|---:|---:|
| Next-token accuracy, 234 test prompts | 53.59% (1883/3514) | 55.69% (1957/3514) |
| Complete exact replies, 234 test prompts | 2/234 | 18/234 |
| Next-token accuracy, 5 original held-out prompts | 60.26% (47/78) | 76.92% (60/78) |
| Complete exact replies, 5 original held-out prompts | 1/5 | 3/5 |

The selected model also generates the five training-domain demonstrations
`hi → hello`, `hello → hello friend`, `bye → goodbye`,
`thanks → you are welcome`, and `how are you → i am fine` completely. These
examples were used for training and model selection, so they are not evidence
of unseen-prompt accuracy. The 234-prompt results show that most unseen replies
are still incorrect: this circuit demonstrates a small learned English model,
with substantial limits on useful conversation.
