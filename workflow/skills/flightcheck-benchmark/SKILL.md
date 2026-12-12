---
name: flightcheck-benchmark
disable-model-invocation: true
description: "Plan, smoke-test, run, resume, or report a matched FlightCheck benchmark."
---

Act as benchmark supervisor. Use the installed `flightcheck benchmark` command, or
`PYTHONPATH=src python3 -B -m flightcheck_cli benchmark` from FlightCheck source.
Keep run state and evidence in a private directory outside any fixture checkout.
Use the same planner from this interview and the CLI. Keep benchmark progress
card-free throughout planning, smoke, execution, and resumption. Do not start,
recover, publish, or update status cards for benchmark runs. Status-card results
and failures have no role in readiness, execution, or scoring. Use benchmark
CLI status, agent status, and retained reports.

1. Pick the four pinned sources or a private, manually configured recent-issue
   replay. For a replay, ask for the pre-fix source, symptom-only brief, allowed
   edits, native checks, independent grader, and known-correct reference. Keep
   its solution out of worker inputs.
2. Offer Codex with FlightCheck, ordinary Codex, Claude with FlightCheck, and
   ordinary Claude. Recommend both workflows within a provider. Use
   `flightcheck benchmark models codex` or `models claude` for choices when
   available; otherwise ask for the model name as shown by the native picker.
   Default to GPT 6.2 Sol for Codex, Opus 5 for Claude, and High effort for both.
   Keep model, effort and client settings matched across each provider's arms.
   Keep the chosen native worker per harness. Assign a Codex reviewer to both
   FlightCheck arms and a Codex auditor to all arms. Ordinary work skips the
   workflow reviewer. Show the separately frozen worker, reviewer and auditor
   settings. Use the selected Codex worker settings for the Codex oversight
   roles, with GPT 6.2 Sol at High effort for Claude-only plans.
3. Default to one repetition per fixture and harness; offer three. Repairs
   happen inside an attempt.

Pass the answers as a private JSON selections file to
`flightcheck benchmark plan --selections FILE --run-dir DIR`. Show the exact
schedule, source/runner/workflow pins, model and effort, fixture readiness,
the user-managed billing label, native agent routes, and time and attempt limits.
The plan digest binds approval. For the
provider-free exercise, use `flightcheck benchmark smoke --run-dir NEW_DIR`; it
opens the same report and uses synthetic provider transport.

Use `status`, `resume`, and `report` with `--run-dir DIR`. Own readiness,
schedule and evidence. Record setup separately, keep quota waits and explicit
unavailable usage. The default measured attempt
ceiling is 150 active minutes excluding quota waits. The default campaign ceiling
is eight elapsed hours, including audit and quota waits. Run the audit within the
remaining campaign time and record any unavailable audit.
Dispatch in frozen arm order. When only part of a block can run, keep the
ordered results and undispatched slots visible. Obtain a separate owner grant
for a complete live four-arm qualification block and separate approval for the
later measured campaign. Report completion separately from correctness evidence.
Use the configured native accounts. The owner manages billing. For an approved
run, use the benchmark agent-status, agent-claim, and agent-reply commands to
bind each Codex request to a native supervising-chat subagent. Use the exact
request message, model, effort and deadline. A fresh request uses
`spawn_agent` with `fork_turns: "none"`. Keep the actual subagent identity
and original reply. For a Codex quota stop, pass the original native events
through `agent-reply` as `quota.events`. A failed same-session turn must report
the native quota error code. Reconcile claims whose stop lacks this evidence.
On a rejected submission, send the validation feedback to
the same verified worker on the original attempt when the runner requests a
correction. Stop a child by its recorded deadline. For a timed-out
claim, confirm the child stopped and record that through agent-reconcile
before you resume the runner. Claude workers run through native Claude Code
named agents. Each operation requires the validated native role schema in
`structured_output.reply`. Display prose is outside the response contract.
Preserve schema failures with their exact operation and private response
receipt. Authorized tool replies continue in the same role session.

A confirmed quota rejection from any role pauses the entire campaign and
publishes partial HTML and JSON. Tell the owner the affected harness, feature
and role, whether a candidate was submitted or graded, and the provider reset
time when available. Retain a completed grade if the audit paused. Use
`resume` only on an explicit owner instruction. A reset, report read, or
controller restart leaves dispatch paused. On resume, recheck availability
and continue the saved operation with the original session, candidate and
prior tool results. Keep the checkpoint and reports accessible if quota still
prevents progress. Missing quota telemetry stays unknown. An approved quota
reservation requires observable capacity across the remaining matched block.
Keep benchmark results private unless separately authorized to publish them.

See the [benchmark guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/benchmark.md)
for selections, calibration, report interpretation, and approval boundaries.
