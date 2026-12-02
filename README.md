# pele-harness

One WebSocket harness for Physical-Engineering's Last Exam. It calls `google-cloud/gemini-4-neon` and keeps the phase order in Python.

The protocol shell is the Pi sample in `google-research/ple` (`sample_submissions/pi-opus`). `serve.py` calls `taskbridge.run`. The string `solve` returns is `done.final_message`. Pi, Hermes, and Antigravity are not installed. The tool allow-list is the same idea as Pi's `task-tools.ts`, applied per phase.

## Phase order

`loop.py` walks one `Phase` value. The order is inventory, prune, register, compute, recompute, emit, then optimize only when `gate_optimize` returns `Allow`, then finish. A hard constraint that is open or failed, a recompute that is not `agree`, a missing declared path, or an empty hard register refuses optimize. A lower `_rev` or `-v` suffix in the same folder is dropped when a higher rank is present. The file stays on disk. Recompute cannot read `/tmp/pele/compute.py`.

Compute and recompute run `python3` on `/tmp/pele/compute.py` and `/tmp/pele/recompute.py` inside the task container. The recompute script must not be a copy of the compute script.

## Checks

```bash
python3 -m unittest tests.test_register_gate
```

Those tests do not call a model.

## One dev task later

Clone `google-research/ple` beside this repo. Accept the Hugging Face dev-set terms, install Harbor `0.20.0` with the `websockets` extra, and start the local model proxy from the kit. Then, from the kit checkout:

```bash
uv run python -m kit check /path/to/pele-harness
uv run python eval/run.py /path/to/pele-harness --task <task-id>
```

`eval/run.py` writes `artifacts/`. Do not hand-edit that directory. This repo does not contain a bakeoff of Gemini 4 Neon, Gemini 4 Carbon, and Claude Opus 5.5. `submission.yaml` stays on `google-cloud/gemini-4-neon`.

Docker was not available in the environment that added this harness, so `kit check` has not been run here.

Ideas taken from other agents are in `docs/grok-rust-ideas.md`.
