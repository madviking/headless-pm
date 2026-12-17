# First orchestration session

**Historical rehearsal.** For work through MCP verification, use the [core build guide](CORE_BUILD.md). The fixed stopping point below belongs only to the first pilot.

**Scope** — One foreground Codex session, one child at a time in this shared checkout, one review followed by at most one implementation and its independent review. This is a supervised rehearsal with v1 MCP. No timer, recurring worker, service restart or live schema upgrade.

## Start in a fresh session

Open the existing `v2` checkout. Give the orchestrator this prompt.

> Act only as the orchestrator. Read docs/development/FIRST_ORCHESTRATION.md, connect to Headless PM through MCP and follow the pilot dispatch order. Register your available models, launch fresh children by role and task ID, wait for their completion and record each execution on the board. Use SOL for coding. Leave planning, implementation and verdicts to their respective identities. Stop at the pilot boundary and report proof links, outcomes and blockers.

## Before dispatch

1. Confirm `git branch --show-current` returns `v2`. Inspect the current base and working tree. Preserve existing changes. All participants follow AGENTS.md. Git is inspection-only. Do not start services, change settings, push or deploy. Tests must use disposable SQLite. Never run tests against the live board or the MySQL configuration in this checkout.
2. Use the connected `headless-pm` MCP server. If unavailable, use the local Python MCP SDK from the checkout's `venv`. Launch `setup/mcp_stdio.py` via `StdioServerParameters` with that interpreter, open `stdio_client` and `ClientSession`, then initialize. Keep registration and dependent calls in the same session, or re-register the same identity after reconnecting. Request scoped localhost access if needed. Stop on denial. Use MCP for all board reads and writes.
3. Check `get_project_context` for **Headless PM v2**, SQLite and this checkout's shared path. The local API is on 127.0.0.1:6969 and the [board](http://127.0.0.1:3001/tasks) is on port 3001. Verify the former scheduled developer is absent or paused. Read `headless-pm://tasks/list` and `headless-pm://documents/recent`. Check for active sessions, locks, unfinished work and previous outcomes. If another writer is active or ownership is uncertain, stop and report it. Never take over a lock.
4. v1 has no orchestrator role. Use a unique `orch_<run>` ID with the v1 `architect` role and `principal` level solely to author run documents through `register_agent` and `create_document`. Do not use a PM identity or take tasks. This separation is procedural until the scoped API and MCP enforcement land.
5. Inspect the host's available child models and reasoning settings. Publish a dated opening document with session ID, provider, actual launchable models, supported efforts, mapping and the single-child limit. For this rehearsal use `gpt-6.2-sol` with high reasoning for the advanced developer slot and a fresh independent QA child with high reasoning. This capability mapping is a pilot assumption. If the model or effort is unavailable, report the gap. Never guess what ran.

## Dispatch order

Read current state before each launch. Use the v1 task ID and stage as the assignment reference. Pass only the generic bootstrap and identifiers to a child with fresh context. Keep project instructions, acceptance criteria, reviewer findings and proof requests on the board. Wait for the child to finish, then confirm the result by reading MCP. Do not edit the backlog, pass private implementation directions or attempt corrections yourself.

| Order | Eligible item | Action |
| --- | --- | --- |
| 1 | #6 at `dev_done` | Launch an independent QA worker. Require a recorded pass before allowing further edits to the shared checkout. |
| 2 | #29 at `created` after #6 passes | Launch one SOL developer. Stop on a blocker. |
| 3 | #29 at `dev_done` | Launch a fresh QA worker who made no contribution. Read the verdict, close the run and stop. |

On resume, skip stages with confirmed completion. If a stage is blocked, rejected, already claimed or ambiguous, refer it to the PM and end. Leave #11 and #12 in their own review queue. Never substitute another task. An idle session launches no children.

### Child bootstrap

> You are the <role> for Headless PM task #<ID>, run <run ID>. Follow the connection and worker procedure in docs/development/FIRST_ORCHESTRATION.md. Retrieve the named task, notes and relevant documents through MCP. Follow the board and repository instructions, record the result or blocker, then exit. Do not delegate or take another task.

## Worker procedure on v1

- Use the connection checks above. Register a unique worker ID per run with `backend_dev` and `senior` for development or `qa` and `principal` for review. These are legacy transport fields. Use the exact assigned ID from `tasks/list`. Unfiltered QA discovery may select an older submission.
- Check stage, branch, dependencies and lock, then `lock_task`. Read back ownership, call `update_task_status` with `under_work` and confirm ownership again. Keep the original stage and all prior notes. v1 releases a lock when leaving `under_work`. These calls are separate and do not provide v2 atomicity.
- **Developer** — Implement only the card. Test in isolation and record the base, file hashes, contribution, commands, results, gaps and human-accessible proof file or link. Submit `dev_done`.
- **QA** — Inspect the precise change, open the proof and replay the checks independently. For #6, MCP document #5 contains the original README and changelog as JSON strings. Hash their UTF-8 bytes against the submission notes. Use the checkout for the remaining 13 files. Do not overwrite subsequent documentation edits. Evaluate the original submission within its stated scope and record outstanding MySQL verification separately.
- **Handoff** — Write an MCP document with the run, task, stage and evidence. QA records pass or rejection, reproducible findings and a 1–5 developer rating against the reviewed contribution. Leave human satisfaction to the human. Pass to `qa_done`. On rejection or blocker, preserve the original stage and findings in notes and return to `pending` for PM disposition. Verify ownership immediately before writing. Append to prior notes because v1 replaces supplied notes. Verify the final state and released lock. On lost ownership, stop without writing.

## Execution history and stop condition

The orchestrator records each launch and completion in [board documents](http://127.0.0.1:3001/communications) under one session ID. Include child ID, task, stage, attempt, requested and actual model and effort, times, contribution, proof, rating reference and outcome. Record unavailable data as unknown. Do not score the work yourself. On interruption, reconcile these documents with the board before resuming. v1 documents are a temporary record. Native inventory, atomic reservations, execution records and scoped permissions are planned in the [transition plan](V2_TRANSITION_PLAN.md).

End with a short report to the human and PM. Include links or file paths to the proof, final statuses, unresolved claims and any decision needed. No automatic release of further work.
