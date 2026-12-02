# Ideas from other agents

Nothing in this file is vendored. The harness does not copy Grok Build, Pi, Hermes, or OpenCode.

`https://github.com/sst/opencode` and `https://github.com/anomalyco/opencode` resolve to the same commit `cccace9f89369dda8effe6645e7c2902a950f205`. The contents API returns `anomalyco/opencode`. That is the official tree. `abhayKashyap03/grok-cli` was not used.

## Grok Build

Repo `https://github.com/xai-org/grok-build`. License Apache-2.0. Read only.

Taken.

1. One preflight result before a tool runs. `crates/codegen/xai-grok-permission-rules/src/gate_preflight.rs` evaluates the request once. Deny beats allow. `GatePreflight::classifier_allowed_decision` keeps a deny even after a classifier allow. `gate.preflight` and `gate.gate_optimize` do that job. Optimize is absent from the legal tool set until the phase is `optimize`, and the gate still refuses the call there when a hard check is open.
2. A named tool must run before a phase ends. `crates/codegen/xai-grok-agent/README.md` describes `completionRequirement`. The harness uses `advance`. A reply that only narrates gets one more user turn that says the text did not run a tool.
3. Narration without a tool call did not happen. `crates/codegen/xai-grok-shell/src/session/templates/goal_task_discipline.md` says a past-tense sentence with no tool call means the action did not happen. Compute and recompute are `python3` execs of scripts in the task container. The numbers recorded on the register come from that stdout, not from the model's prose.

Rejected.

- The bash command splitter and shell permission policy in `crates/codegen/xai-grok-permission-rules/src/`. The task container is already the sandbox. A second command parser is a large surface and the wrong threat model.
- Yolo mode, dream memory, and the session actor in `crates/codegen/xai-grok-shell/src/session/acp_session_impl/run_loop.rs`. Those are interactive product machinery.
- Subagent spawn in `crates/codegen/xai-grok-shell/src/agent/mvp_agent/subagent_spawn.rs`. A second copy of the same model is the solver these tasks were filtered against.
- Web search. The serve container may call only the declared model host.

## PLE samples

Kit checkout used as a kit, not as a pull-request target. `sample_submissions/pi-opus` and `sample_submissions/hermes-opus`.

Taken.

- Pi's protocol shell. `sample_submissions/pi-opus/serve.py` is `taskbridge.run(harness.solve)`. The return value becomes `done.final_message`, including on cancel, because `taskbridge.py` sends `session.final_message` when the handler is cancelled. That file is copied, with the Google copyright and Apache-2.0 header kept.
- Pi's explicit tool boundary. `sample_submissions/pi-opus/task-tools.ts` replaces `read`, `write`, `edit`, and `bash` so they hit the task container. `loop.legal_tools` is that allow-list, cut down by phase. `write_file` is closed during inventory, prune, and register.

Rejected.

- Running the Pi binary. `sample_submissions/pi-opus/harness.py` `solve` starts `pi --print` and lets Pi pick every tool. That is how a cost search starts while a hard constraint is still open. Installing `@earendil-works/pi-coding-agent` would also vendor `badlogic/pi-mono`.
- Hermes as the loop. `sample_submissions/hermes-opus/serve.py` runs one `hermes chat` process. File tools go through the `task_env` terminal plugin, so a preflight cannot refuse optimize before bash. `submission.yaml` clones `NousResearch/hermes-agent` at install.
- Antigravity. `sample_submissions/agy-gemini/serve.py` drives a closed `agy` binary and loads every MCP tool up front. The CLI cannot refuse optimize in our code. It was not the protocol shell.

## OpenCode

Official tree `https://github.com/anomalyco/opencode` at the commit above.

Taken.

- A step cap that disables further tool turns. `packages/core/src/session/runner/max-steps.ts` tells the model to stop and summarize when the cap is hit. Each phase here allows 8 model steps, then the harness calls `advance` itself.
- A tool that ends the turn. `packages/core/src/session/runner/step.ts` sets `endsTurn` when `endsTurnTool` succeeds. `advance` is that tool.

Rejected.

- Interactive permission prompts and the question tool in `packages/core/src/session/runner/step.ts` (`Permission`, `QuestionTool`). There is no person on the WebSocket.
- Compaction that can drop the register. `packages/core/src/session/compaction.ts` is a transcript product. The register is a Python value, not a scratch message the compactor may cut.
- `packages/core/src/session/prompt.ts` attachment and skill loading. The task files live in the task container, not in this process.
