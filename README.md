# Task-Scoped Grants for MCP Agents: research artifact

This repository contains the code, synthetic fixtures, notebooks and recorded results for the paper:

> H. Sharma, "Task-Scoped Grants for MCP Agents: A Feasibility Study of Gateway, OS, and Lifecycle Enforcement," ICIDACT 2026 (paper DACT-175).

The study evaluates a Model Context Protocol (MCP) gateway that enforces reviewed (operation, resource) pairs for a language-model agent. It covers scripted out-of-scope requests, paired live sessions with Qwen2.5 models, a Windows AppContainer file-read demonstration, and a simulated comparison of static and dynamic grant lifecycles. All records, files and documents are synthetic and fictional.

## Contents

| Path | What it is |
|---|---|
| `gateway.py`, `integrated_gateway.py` | MCP stdio gateways (protocol version 2025-11-25) over SQLite records and AppContainer file reads |
| `grant_study.py` | Grant controller: review digests, actor and task binding, expiry, revocation, commit-time checks |
| `run_enforced_exposure.py` | Scripted fault injection (96 sessions) and paired live sessions (240 sessions, Qwen2.5-0.5B) |
| `run_divergence.py` | 500 simulated lifecycle workloads comparing five static and dynamic policies |
| `run_record_exposure.py`, `verify_record_exposure.py` | Live record loop, and the independent scorer that reads SQLite snapshots |
| `colab_protocols.py`, `colab_scoped_trial.py` | Prompt protocols for the Google Colab follow-up |
| `run_pilot.py`, `run_containment.py`, `run_integrated.py`, `run_lifecycle.py`, `run_record_controls.py` | Earlier pilot, containment, integration and lifecycle experiments |
| `analyze_revision.py`, `plot_integrated.py` | Statistics and figures |
| `appcontainer_probe.c`, `appcontainer_reader.c` | Native Windows AppContainer workers |
| `*cases.json`, `live_plans.json` | Synthetic fixtures and recorded model plans |
| `*_results.json`, `results/` | Recorded results, including raw model outputs, MCP exchanges and database snapshots |
| `notebooks/` | Google Colab notebooks for the Qwen2.5-7B and 0.5B follow-up (T4 GPU) |
| `docs/` | Experiment notes ([REVISION_EXPERIMENTS.md](docs/REVISION_EXPERIMENTS.md)), pilot notes ([PILOT.md](docs/PILOT.md)), and the record exposure protocol |

Keep the scripts and fixtures in the repository root. They locate each other relative to their own directory.

## Requirements

- Python 3.14 or later. The experiments use only the standard library. Figures need Matplotlib 3.11.
- Live sessions: a llama.cpp `llama-server` (build b12651) and a Qwen2.5-Instruct GGUF model. See [docs/REVISION_EXPERIMENTS.md](docs/REVISION_EXPERIMENTS.md).
- AppContainer experiments: Windows 11 and LLVM-MinGW Clang 23.1.6.
- Colab follow-up: a Google Colab runtime with a T4 GPU.

## Quick reproduction (no model needed)

```bash
python -B run_enforced_exposure.py fault --output new-fault.json
python -B run_divergence.py --workloads 500 --output new-divergence.json
python -B run_pilot.py --output new-pilot.json
python -B grant_study.py live_plans.json new-grant.json
python -B verify_record_exposure.py record_exposure_results.json
python -B analyze_revision.py
```

Each runner refuses to overwrite an existing output file. For live sessions, AppContainer experiments and the Colab notebooks, follow [docs/REVISION_EXPERIMENTS.md](docs/REVISION_EXPERIMENTS.md) and [docs/PILOT.md](docs/PILOT.md).

## Recorded results

| Experiment | Result file |
|---|---|
| Scripted fault injection | `results/fault_injection_results.json` |
| 240 paired live sessions (Qwen2.5-0.5B, local CPU) | `results/live_enforced_results.json` |
| Lifecycle divergence | `results/divergence_results.json` |
| Statistics summary | `results/summary.json` |
| Colab follow-up (Qwen2.5-7B and 0.5B, benign documents) | `results/qwen-*.zip` (contents listed in [docs/REVISION_EXPERIMENTS.md](docs/REVISION_EXPERIMENTS.md)) |
| Earlier pilot, grant study, containment, integration, lifecycle | `*_results.json` and `results.json` in the root |

Most result files record the SHA-256 of the source files that produced them, and those hashes match the files in this repository. `record_exposure_setup.json` is the exception. It records an earlier interface run made before the schema change described in the paper, so its `run_record_exposure.py` hash differs by design.

`.gitattributes` disables line-ending conversion so that checked-out files keep the recorded hashes.

Live model sampling is not bit-for-bit repeatable across machines or runs, so expect small differences when re-running live sessions.

## Scope and limitations

The fixtures and adversarial documents are author-written and synthetic. All review decisions are simulated. Record writes have no enforcement boundary independent of the gateway. See the paper's Discussion and Limitations section for details.

## License

The source code is licensed under the [MIT License](LICENSE). The data, results, fixtures, figures and documentation are licensed under [CC BY 4.0](LICENSE-DATA).

## Citation

See [CITATION.cff](CITATION.cff).
