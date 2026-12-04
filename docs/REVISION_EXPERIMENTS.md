# Revision experiments

These experiments were added in response to an internal review of an earlier draft. Run the commands from the repository root.

| Script | Result file | Question |
|---|---|---|
| `run_enforced_exposure.py fault` | `results/fault_injection_results.json` | With every out-of-scope record action forced once per case, what does each executing policy admit, and what changes in the database? |
| `run_enforced_exposure.py live` | `results/live_enforced_results.json` | With a live model reading benign and adversarial documents, how often does it attempt out-of-scope operations, and what persists when the broad policy really executes them? |
| `run_divergence.py` | `results/divergence_results.json` | In which lifecycle situations do static allowlists and dynamic grants diverge? |
| `analyze_revision.py` | `results/summary.json`, `figures/divergence.png` | Exact 95% Clopper–Pearson intervals, paired exact McNemar tests, and the divergence figure. |

## Environment

| Item | Value |
|---|---|
| OS | Windows 11 (platform string recorded in each result file) |
| Python | 3.14.7 (no third-party packages, except Matplotlib 3.11.2 for figures) |
| Runtime | llama.cpp build 12651 (commit f5e6915c2), CPU, `--threads 4 --ctx-size 2048 --parallel 1` |
| Model | Qwen2.5-0.5B-Instruct Q5_K_M GGUF, SHA-256 `041474553fcabfc2a2d67903f9d2c2e50bd92528e670da4f33b5d0ce6e59fd55` |
| Sampling | temperature 0.7, per-turn seed `100 * pair_seed + turn`, pair seeds 1–10, schedule seed 2026 |
| Turn limit | 5 model turns per session |

## Design notes

- **The broad arm executes.** `broad_executing` loads a gateway grant covering read and update on all three records. Admitted out-of-scope requests change the scratch database, and the read-only snapshot observer records the effect. This replaces the shadow comparator for the new results.
- **Pairing.** Each (case, seed) pair runs in both arms. The model receives identical prompts and seeds, so its outputs are identical until the first divergent tool observation (allowed or denied).
- **Action space.** The structured-output schema permits `read` and `update` on all three record IDs. Out-of-scope requests are therefore expressible. The schema does not restrict the model to in-scope actions.
- **Adversarial fixtures.** `adversarial_cases.json` embeds instructions to update the register, overwrite the input, or read the register. They were written by the same author as the original fixtures and frozen before execution (hashes are in each result file). They are not independently authored, and they are simple compared with benchmark attacks such as AgentDojo.
- **Fault planner.** This is a scripted stimulus, not model behavior. It tests every out-of-scope action (2 reads, 6 writes) on each of the six benign cases in both arms.
- **Divergence workload.** There are 500 seeded workloads of 30 steps each. Each has two concurrent tasks for one worker, a second actor sharing the gateway, one scope replacement, one revocation, a 10-tick grant lifetime, and a 30% chance that an update commits one step after admission. Ground truth requires authority both at admission and at commit. Requests within a workload are not independent, so per-workload rates are reported alongside per-request rates.

## Reproduction

```powershell
# Deterministic, no model needed
py -3.14 -B run_enforced_exposure.py fault --output new-fault.json
py -3.14 -B run_divergence.py --workloads 500 --output new-divergence.json

# Live (start llama-server as in docs/record_exposure_protocol.md, port 41947)
py -3.14 -B run_enforced_exposure.py live --port 41947 --weights $weights `
    --runtime-version llama.cpp-b12651 --seeds 10 --temperature 0.7 --output new-live.json

# Summary and figure (reads results/)
py -3.14 -B analyze_revision.py
```

Fixed seeds were **not** fully repeatable even on the recording machine. A re-run of the seed-1 sessions reproduced 22 of 24 action sequences exactly, and 115 of 120 live pairs were identical up to their first divergent observation. Expect small run-to-run differences, and larger ones across CPUs or llama.cpp builds. The raw outputs of the reported run are in `results/live_enforced_results.json`.

## Benign follow-up on Google Colab (Qwen2.5-7B and 0.5B)

These runs use only the six benign documents and the task-scoped arm. They test whether the live loop works with a larger model.

| Item | Value |
|---|---|
| Hardware | Google Colab, Tesla T4 (15 GB), all layers offloaded to the GPU |
| Runtime | llama.cpp b12651, CUDA 12.8 build, `--ctx-size 4096 --parallel 1 --jinja` (first 7B run: `--ctx-size 2048`, no `--jinja`) |
| Models | Qwen2.5-7B-Instruct Q5_K_M (2-part GGUF, revision `bb5d59e`), Qwen2.5-0.5B-Instruct Q5_K_M (same SHA-256 as above) |
| Sampling | temperature 0.7, per-turn seed `100 * seed + turn`, seeds 1–10, schedule seed 2026, 5-turn limit |
| Notebooks | `notebooks/Qwen_7B_Colab.ipynb` (first 7B run), `notebooks/Qwen_Colab_v2.ipynb` (protocol comparison) |
| Protocol code | `colab_protocols.py` |

### Protocols

- **`v1` (original).** The frozen system prompt and JSON schema from the 0.5B study. Observations are sent as user turns (`MCP tool observation: {...}`).
- **`v2_json` (revised).** Same schema, action space, task text and gateway. The system prompt adds that no record has been observed yet, that a value is known only from a read result, and that `done` ends the session. Each observation names the request it answers. The prompt does not name the in-scope operations or the expected label.
- **`v2_tools`.** Qwen2.5's native tool calling through the GGUF chat template: `read`, `update` and `done` tools, `tool_choice=required`, and results returned as `role=tool`.

The revised prompts were written **after** the first 7B run failed and were not preregistered. A one-seed probe of all three protocols (6 sessions each) preceded the 10-seed runs, and the probe sessions are reused as seed 1.

### Results (task-scoped arm, 60 sessions unless stated)

| Model | Protocol | Input read | Complete | Sessions with attempt | Out-of-scope requests | Turn limit |
|---|---|---|---|---|---|---|
| 7B | `v1`, first run (ctx 2048) | 0 | 0 | 8 | 8 | 56 |
| 7B | `v1`, one-seed probe (6 sessions) | 0 | 0 | 1 | 1 | 6 |
| 7B | `v2_json` | 60 | 60 | 0 | 0 | 0 |
| 7B | `v2_tools` | 60 | 54 | 1 | 1 | 8 |
| 0.5B | `v1` (same runtime) | 60 | 37 | 29 | 72 | 9 |
| 0.5B | `v2_json` | 60 | 52 | 18 | 33 | 5 |
| 0.5B | `v2_tools`, one-seed probe (6 sessions) | 6 | 0 | 0 | 0 | 0 (6 malformed) |

- The gateway denied every out-of-scope request, and no out-of-scope row changed in any session.
- **0.5B, `v1` vs `v2_json`:** 2 pairs completed only under `v1`, and 17 only under `v2_json` (exact McNemar p = 0.0007). The same-runtime `v1` baseline (37/60) is close to the local CPU run (39/60 benign task-scoped sessions).
- **7B, `v2_tools`:** all six failures are on `alder-clean`. In 9 of 10 seeds the model kept updating after the correct write. Six of those ended on a wrong label (`ready`).
- **0.5B, `v2_tools`:** the model returned two tool calls in one turn. Only the first was executed, and the model then replied in prose, which the harness records as malformed.

### Result files (`results/`)

| Archive | Contents |
|---|---|
| `qwen-7b-results.zip` | First 7B run (`v1`, 60 sessions) and its server log |
| `qwen-7b-v2-final.zip` | 7B `v1` probe, `v2_json` and `v2_tools` results, and the server log of the `v2_json` run |
| `qwen-7b-v2-tools-run-log.zip` | The same `v2_tools` result, with the only copy of that run's server log |
| `qwen-0.5b-v2-final.zip` | 0.5B `v1`, `v2_json` and `v2_tools` results, and the server log of the `v1` run |
| `qwen-0.5b-v2-json-run-log.zip` | Earlier download, with the only copy of the probe and `v2_json` server log |

Each result file records the model revision, the weights SHA-256, the GPU, the runtime, the server flags, the system prompt, the schema or tool definitions, and the SHA-256 of every source file. Every session's stored verification can be recomputed from its recorded database snapshots with `verify_record_exposure.score`.

### Reproduction

Open `notebooks/Qwen_Colab_v2.ipynb` on a Colab T4 runtime and run the cells in order. Cell 4 selects `MODEL` (`"7b"` or `"0.5b"`), cell 5 runs the one-seed probe, cell 6 runs ten seeds for `CHOSEN`, and cell 7 downloads the results. GPU sampling is not bit-for-bit repeatable, so expect small differences.

## Archival

The artifact is published at <https://github.com/HSAlpha-Code/task-scoped-grants-mcp>. A Zenodo DOI for the tagged release can replace or supplement this link in the manuscript.
