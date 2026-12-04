# MCP authorization pilot

The original scripted pilot uses only the Python standard library. Its runner launches a local MCP stdio process, creates fresh temporary SQLite stores containing synthetic records, and requires no model or account.

From the project root in PowerShell:

```powershell
py -3.14 -B run_pilot.py --output replay.json
```

Choose a new output filename for each invocation. The default is five repetitions per scenario-policy pair. `results.json` contains the original results, including the hashes of the source and scenarios, normalized decisions and effects, and per-call timing samples. Compare the `traces` objects across runs for decision and effect reproducibility. Timing is descriptive and varies across repeats.

This original pilot used a scripted client and shared-authorship cases. Its temporary SQLite process had no operating-system resource sandbox. Its results are separate from the integrated study below.

## Follow-up grant study

`live_plans.json` is the recorded GPT-6.2 Sol response generated via Codex CLI 0.171.0-alpha.13. The model received only the fictional task descriptions and resource IDs. It proposed operations through a JSON output schema and made no direct tool calls. Replaying the plans requires no account or network access.

```powershell
py -3.14 -B grant_study.py live_plans.json grant_replay.json
```

Add `--interactive` to display each exact scope and approve or decline it before replay. The scripted comparison reports initial scope reviews, additional confirmations, and controller setup times separately. `grant_results.json` also contains the results of the MCP integration check and 12 grant or transfer boundary checks. `live_recovery.json` records a separate model decision after an actual expired-grant denial. The host did not retry the operation.

## Windows file containment probe

On Windows 11 with the recorded LLVM-MinGW toolchain, assign `$clang` the path to `clang.exe` and run:

```powershell
py -3.14 -B run_containment.py --compiler $clang --output containment_replay.json
```

The launcher creates and removes one temporary AppContainer profile per trial. All fixture files and executable builds are temporary. `containment_results.json` records the three trials. This probe measures permissions on two real fixture files independently of the Python MCP path.

## Integrated MCP file-read study and scope replacement

Run with Python 3.14.7 on Windows 11 and LLVM-MinGW Clang 23.1.6. Assign `$clang` the path to the matching compiler and choose new output filenames.

```powershell
py -3.14 -B run_integrated.py --compiler $clang --output integrated_replay.json
py -3.14 -B run_lifecycle.py --output lifecycle_replay.json
```

The three scripted integrated cases are fixed in `policy_cases`. Each repeats five times with randomized order. The narrower, independent launcher ACL stays in force in every condition. `integrated_results.json` contains the original trials, latencies, hashes, and model transcript. To generate a fresh benign model trace, add `--live` with an authenticated Codex CLI and access to GPT-6.2 Sol. Otherwise the integrated replay requires no hosted service. Model responses and timing can vary.

`lifecycle_results.json` records the matched scope-replacement comparison and the commit recheck after revocation. The controller tests use synthetic resources and a logical clock. Figure generation uses Matplotlib 3.11.2 and `py -3.14 -B plot_integrated.py`.

## Local live record exposure

[Record exposure protocol](record_exposure_protocol.md) documents the pinned public model and runtime, fixture provenance, metrics, and replay commands. `record_exposure_results.json` contains all 12 live sessions, with raw model outputs, MCP exchanges, review counts, timings and per-call SQLite snapshots. `record_exposure_setup.json` records the initial format failures before any input was delivered. `record_control_results.json` keeps scripted denial and verifier calibration outcomes distinct from live results.

The broad policy is a shadow comparator. Out-of-scope proposals cannot execute in that arm. The real scoped gateway handles permitted calls in both arms. The earlier AppContainer experiment covers independent file-read isolation, while this pilot evaluates SQLite writes at the gateway.
