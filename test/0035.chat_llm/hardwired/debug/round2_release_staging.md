# Round 2 release staging

This is a staging plan, not a release or model-promotion receipt. All previous
packages and the current default stay unchanged until the parent selects the
final model and seals the independent circuit proofs.

Create a fresh directory, for example
`/tmp/phy-engine-chat-byte-product-round2-16g-20261014`. Preserve the previous
77 MiB package `/tmp/phy-engine-chat-byte-product-16g-20261014` and its manifest.

## Circuit candidates

| Role | Remote build directory | Automatic/manual elements | Input/output clocks |
|---|---|---:|---:|
| Minimum candidate | `build-embedded/round2-accepted-h16-int5-q4-factored-rom` | 8,858 / 8,856 | 306 / 878 |
| Faster candidate | `build-embedded/round2-accepted-h16-int5-q4-paired-mac2-bias-low3` | 9,401 / 9,399 | 178 / 498 |
| Intermediate measurement | `build-embedded/round2-accepted-h16-int5-q4-paired-mac2-low3` | 9,370 / 9,368 | 178 / 526 |

All three have passed the four original RTL suites and full native SAV replay,
including byte input, replies, terminal history and scrolling. Both faster
candidates use the unchanged accepted model SHA
`081248478f06be0cc4377fcd8292e61a8f4aafe3fce319e9db10ecf17a3005dc`.
The minimum retains the current core SHA `654cdca...` and the original ROM
module interface. The faster core uses one paired-ROM port and two signed
products; its core SHA is `1bc2c96e...` and paired ROM SHA is `7eb71702...`.

The final package should contain only the minimum and faster SAVs plus their
complete source trees, original ROM archives, model JSON, source/compiler
hashes, area receipts, independent proofs, native replay receipts and clock
budgets. The intermediate 526-clock measurement needs only its small receipts.

## Measured dialogue clock budgets

| Candidate | hi Enter→ready | hello Enter→ready | bye Enter→ready | 63 visible characters + EOS core bound |
|---|---:|---:|---:|---:|
| Minimum 878 | 6,492 | 13,256 | 8,552 | 56,193 |
| Paired 526 | 3,868 | 7,912 | 5,096 | 33,665 |
| Paired 498 | 3,700 | 7,548 | 4,872 | 31,873 |

Divide by 20,000 only for nominal simulation-clock seconds. These figures do
not measure PhysicsLab wall time. Each build directory contains the settled
RTL oracle and `latency.json`; the 498 candidate initially uses
`latency-observed.json`, whose core-cycle input is explicitly an interface-only
observer. Replace that staging reference with a new `latency.json` bound to the
independent paired arithmetic/protocol seal before releasing it.

## Final model and audit binding

Wait for both 1,800-second workers and the shared 16 GiB/no-swap audit. Select
using the sealed validation procedure; read the held-out test only at its
authorized final evaluation. If the selected file changes learned integer
coefficients, generate and recount the actual candidate and independently
prove it. The initial doubled Q5 area is not an area guarantee for odd learned
Q5 coefficients.

If only training metadata changes, use `bind_model_to_proven_hardware.py` with
the exact selected JSON, proven JSON, core, ROM, export receipt, independent
core proof and native acceptance receipt. It checks all seven tensors (1,614
integers), semantic format fields, all 2,048 padded ROM words and proof/SAV
hashes. Include that explicit binding in the final manifest; do not silently
substitute a JSON with a different SHA.

Include the new conditional-round training/resource receipts and the workflow
sources after their final audit. Keep any rejected learned model clearly
experimental and separate from the released weights. Copy the same compiler
and native checker identities from the previous package. Finish with a manifest
covering every packaged content file and independently verify it on SSH and
after copying to local `/tmp`.
