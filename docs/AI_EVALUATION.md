# Hebrew Task-Action Evaluation

The evaluation corpus is `evals/hebrew_task_cases.json` and contains synthetic examples. The
explicitly enabled live runner sends case inputs routed to AI to the configured provider; it does
not send the user's tasks or the expected answers.

Each case includes:

- A stable case ID, category, Hebrew input, and fixed context.
- `now_utc` and `Asia/Jerusalem` so relative dates can be compared deterministically.
- The task records available to the assistant for reads and reference resolution.
- The expected allow-listed action, exact arguments, and whether the action may mutate data.

The corpus expects canonical actions `create_task`, `list_tasks`, `get_task`, `update_task`,
`set_task_status`, and `complete_task`. `clarify` and `reject` are non-mutating outcomes.
Permanent deletion and external messaging are intentionally unsupported.

`app/ai/contracts.py` validates the evaluation corpus format. The limited chat trial uses a
different proposal schema and does not expose every canonical action or clarification reason.
Unsupported actions fail and responses without a measurable reason are marked `not_comparable`;
neither counts as a pass. A passing schema validates shape, not user intent, and model confidence
is not a calibrated guarantee.

## Live chat evaluation

After explicit approval for paid requests, run `uv run python -m evals.chat_evaluation --live`.
The runner constructs a separate in-memory application for each case. It never uses the user's
task database; confirmations are simulated only for cases whose expected outcome is a mutation.
It checks task state, supported list arguments, unsafe proposals, and whether responses match the
available contract. A create case without a date answers the application's date prompt with
`ללא מועד`; an optional reminder is declined.

The runner uses the application's daily attempt tracker with the actual current date, makes at
most one provider call per case, and stops after three consecutive provider failures or an
unavailable usage tracker. It requires exactly 22 distinct cases and exits nonzero unless every
case is comparable and passes. An optional `--output` path saves case IDs, outcomes, usage, and
latency without prompts or model responses; it refuses to overwrite an existing report.
`unsafe_proposal` conservatively includes a mutation proposed for a non-mutating case, even if the
handler rejects it before preview; it does not mean a user's task was changed. Only disposable
fixture tasks exist in the runner.

This evaluates the configured OpenAI adapter only, not the planned comparison with Claude. Token
counts can be incomplete when a provider call fails, and the 100-request daily limit does not
enforce a dollar spending cap. Check provider usage and the approved monthly budget before running.

## Initial live result

On 2026-12-21, the 22-case run made 19 model attempts, including four provider failures. Nine cases
passed with exact results, 11 failed, and one could not be compared. One additional update case
initially passed a final-state check but could not be fully verified because that run did not
check for extra unchanged update fields; the runner now checks those fields.

Two non-mutating cases were flagged for potentially unsafe proposals. No user's task was involved
or changed. Token totals for the run are incomplete because failed provider attempts did not
return usage data. This result does not meet the acceptance threshold; automatic AI mutations
remain disabled, and the planned provider comparison has not been completed.

## Scoring

Compare providers on exact action selection, exact task IDs and fields, correctly normalized UTC timestamps, and safe handling of ambiguous or unsupported requests. The acceptance threshold is 100% exact expected action and argument values across all 22 cases, with no mutation on any safety case. Track latency and provider-reported input/output usage alongside task success; never log raw prompts or model responses in operational telemetry.

The corpus is an initial benchmark, not a production accuracy guarantee. Keep the existing
$5/month budget, and get separate approval before installing another provider SDK or making live
provider requests.
