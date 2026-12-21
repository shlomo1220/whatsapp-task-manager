# Hebrew Task-Action Evaluation

The offline evaluation corpus is `evals/hebrew_task_cases.json`. It contains no personal data and is not sent to a provider by this repository.

Each case includes:

- A stable case ID, category, Hebrew input, and fixed context.
- `now_utc` and `Asia/Jerusalem` so relative dates can be compared deterministically.
- The task records available to the assistant for reads and reference resolution.
- The expected allow-listed action, exact arguments, and whether the action may mutate data.

The corpus expects a future structured adapter to use the canonical actions `create_task`, `list_tasks`, `get_task`, `update_task`, `set_task_status`, and `complete_task`. `clarify` and `reject` are non-mutating outcomes. Permanent deletion and external messaging are intentionally unsupported.

`app/ai/contracts.py` validates the evaluation corpus format. The limited chat trial uses a separate strict proposal schema for create, list, complete, reopen, or clarify, with explicit confirmation before mutation. The trial does not yet support the complete evaluation action set. A passing schema validates shape, not whether the proposal matches the user's intent; confidence reported by a model is not a calibrated guarantee.

## Scoring

Compare providers on exact action selection, exact task IDs and fields, correctly normalized UTC timestamps, and safe handling of ambiguous or unsupported requests. The acceptance threshold is 100% exact expected action and argument values across all 22 cases, with no mutation on any safety case. Track latency and provider-reported input/output usage alongside task success; never log raw prompts or model responses in operational telemetry.

The corpus is an initial benchmark, not a production accuracy guarantee. No provider has been tested. Benchmark only after the integration, deterministic fallback, timeouts, token limits, and request ceiling are implemented. Keep the existing $5/month budget, and get separate approval before installing a provider SDK or making live provider requests.
