# Headless PM v2 core build

Use this guide for the development board while v2 is under construction. The [first rehearsal](FIRST_ORCHESTRATION.md) and its follow-up ended at fixed task boundaries. Their task lists, exclusion of #11 and #12 and instructions to end after one verdict do not apply here. This guide describes a workflow. Starting it requires a current PM authorization on the board.

## Orchestrator prompt

> Resume the authorized core build on the existing v2 checkout. Act only as orchestrator. Read docs/development/CORE_BUILD.md and the current PM authorization through MCP. Reconcile the live board, dispatch one fresh child by role and card ID, wait for it, verify the handoff and repeat within the same session. A successful child, QA verdict, context compaction or progress report is a checkpoint. Continue immediately with eligible work. Keep dispatching independent work if another path is blocked. End when the core acceptance check passes, the user stops the run, or no authorized action can advance it. Record the exact reason and next action on the board.

## Scope and dependencies

Core means a complete, recoverable assignment through the supported MCP clients. Dashboard extensions, cross-platform rollout, production migration and release approval stay separate. Use verified status and recorded evidence together for dependencies. Require a reproducible proof file or link, never a status alone. Check the [transition plan](V2_TRANSITION_PLAN.md) and exact card text for acceptance criteria and proof.

| Card | Requires independent approval of | Outcome |
| --- | --- | --- |
| #7 | #6, #29, #30, #31 | Reserve one eligible stage atomically, bind the intended worker and reject duplicate claims. |
| #8 | #7 | Save checkpoints, renew ownership, recover lost launches and reject stale work. |
| #32 | #7, #29 | Attribute each attempt and contribution. Keep reported and observed model settings distinct. |
| #9 | #8, #31, #32 | Link proof and an independent verdict to each submission, retain ratings and route rejected work back for correction. |
| #10 | #7, #8, #32, #9 and earlier phase 2 work | Verify permissions, races and recovery on SQLite and disposable MySQL. |
| #11, #12 | Already submitted | Independently verify setup in isolated client profiles and hierarchy creation through MCP. Review the current implementation, capturing exact files and hashes. |
| #13 | #10 | Share the Python client and preserve CLI behavior. |
| #14 | #13 | Offer role-scoped MCP tools, enforce permissions and preserve the manual path. |
| #15 | #11, #12, #14 | Verify supported transports, CLI and the full four-role handoff. |

Prefer the order shown. Review a new submission before starting another implementation in this checkout. #8 and #32 can progress independently after #7. #11 and #12 can run whenever their submitted work is available. Neither a blocked sibling nor a test environment failure should hide an eligible card. Do not waive a dependency or mark a partial check complete.

## What the PM must settle before release

- **#7 and #14** — Use distinct provisioned worker identities. Bind a reservation to its intended identity before launch. The child supplies its own credential through the host's supported mechanism. Keep tokens out of prompts and board records. Verify that a different worker with the same role cannot read the reserved payload or claim it. Test this with separate client sessions. If the host cannot isolate credentials, document the limitation and keep live cutover blocked.
- **#8, #32 and #9** — Preserve the run ID, attempt and exact contribution through every retry. Keep an accessible copy of the submitted change and proof before later edits touch the checkout. Use a private project artifact location outside the tracked tree. A hash can verify the copy but cannot recover a missing file. Separate requested from observed model settings.
- **#10 and #15** — Establish test environments and a transport list early. Test stdio and Streamable HTTP plus any other advertised implementations. Document the status of the other adapters in the [baseline inventory](V1_BASELINE.md#client-and-transport-differences-at-191061a). Retain a working v1 control path during development.

## Start and resume

1. Confirm the existing `v2` checkout, base, current changes and board identity. Use the shared checkout’s v1 MCP connection. If native tools are absent, open a Python MCP SDK ClientSession through stdio_client, launching setup/mcp_stdio.py with the checkout’s venv interpreter. Initialize, verify project context and register before writes on each new connection. Request scoped localhost access if needed. Respect denials. Use MCP for all board operations. Follow AGENTS.md. Keep Git inspection-only. Preserve existing work. No live database tests, changes to running services, scheduling, external messages, commits, pushes or deployment. Test fixtures can use isolated resources authorized for the run.
2. Use `get_project_context` and `headless-pm://tasks/list`. Confirm Headless PM v2, SQLite and this shared path. Read notes, branch, dependencies, lock and status by exact ID. Check `headless-pm://documents/recent` for current ownership and decisions. It returns only 20 documents. Keep a compact current checkpoint with run ID, PM authorization reference, scope, restrictions, active child, last verdict, attempts, blockers, proof paths and next eligible IDs. Refresh that summary after every handoff. Keep essential evidence and release references in task notes too. Never infer permission from a missing document.
3. Reconcile any active child and lock before dispatch. Wait for live work. A wait timeout is not a failure. Never take over another worker’s lock. Treat an unexplained lock or an unlocked `under_work` as a recovery decision. If the shared checkout may still be changing, pause writes. A restart requires a fresh check of the board and any preserved proof. Do not rerun an approved stage.
4. Use a unique v1 `orch_<run>` identity, role `architect`, level `principal`, only for run documents. Publish the available model inventory, actual host limitations and one-child capacity. v1 enforces this separation only by convention. Use fresh children with no inherited conversation. Use SOL for coding with the card's effort. Request independent QA with high reasoning. Record actual provider, model, effort, cost and usage only when known. Never lower a requirement silently.

## After every child

Read back the stage and lock. Record the execution, proof and outcome. Then repeat this decision process in the same session.

| Board state | Action |
| --- | --- |
| An eligible submission is `dev_done` | Dispatch a new independent QA worker. Exclude every contributor, including earlier attempts. |
| A check failed with reproducible findings | Return it to the PM for a scoped repair decision. Once released, dispatch SOL and repeat independent QA. Retain every prior verdict. |
| A released card is `created` and its prerequisites passed | Dispatch a developer. For verification cards #10 and #15 dispatch QA directly by ID. |
| A pending card is ready for release | Ask a separate PM child to check the standing authorization, prerequisites, scope and proof request through MCP. Only that PM may release it. Re-read the result. |
| A card is blocked | Preserve the stage and exact missing input. Continue with unrelated eligible cards. Never retry a known blocker without new evidence. |
| No child is active and no path can progress | Identify the specific decision, missing privilege or environment failure. Report the affected IDs and next safe action. A queue of pending cards alone is not proof of completion. |

If nothing is released yet, check for PM decisions due before declaring idle. A PM child may process several independent releases in one pass. Distinguish an ordinary QA rejection from a blocker. Permit up to two correction cycles per failing card under an unchanged acceptance criterion when authorized. Never exceed a stricter PM limit. Stop repeating the same failure without a new approach. Escalate that card with evidence and try an independent one. A global setup or ownership conflict stops unsafe writes.

Keep implementation directions on the board. The orchestrator cannot edit scope, issue releases, implement corrections or approve work. The PM cannot launch workers. The user may stop or narrow the run at any time. Do not use timed polling. Send children this generic assignment only.

> You are the <role> for Headless PM task #<ID>, run <run ID>, attempt <attempt>. Follow docs/development/CORE_BUILD.md. Get the assignment, prior decisions and proof requirements from MCP. Complete only your role, preserve existing evidence, report the outcome through MCP and exit. Do not delegate.

## Child responsibilities on the v1 board

- **PM** — Use a separate `pm` identity. Read the current PM authorization, task and prerequisite verdicts. For a permitted release append the decision and proof expectation to the existing notes and mark the unlocked card `created`. For a rejected implementation, release the same scoped card for correction under the authorized rework rules. For a failed verification card identify the responsible implementation and preserve the failed check for replay. Never turn an environment failure into a pass. Put scope changes and decisions outside the authorization before the human.
- **Developer or QA** — Use the [worker procedure](FIRST_ORCHESTRATION.md#worker-procedure-on-v1) with a fresh ID. Check the exact role and stage, lock by ID and verify ownership before entering `under_work` and before submitting. Append to prior notes. Include base, submission hashes, proof file or link, tests, gaps, original stage and run ID. Keep proof accessible across later edits. No second assignment in a child.
- **QA** — Reproduce the result, inspect proof and record a pass or actionable rejection against the exact contribution. Keep developer ratings distinct from human satisfaction. #10 and #15 are independent verification jobs. Start those from `created`, record verified evidence before passing to `qa_done` and leave product fixes to SOL. A skipped required check is a blocker. A rejection or blocker returns to `pending` with its cause, evidence and intended next stage. Exiting `under_work` releases the v1 lock. Confirm that it cleared.

## Acceptance and evidence

Use disposable SQLite for ordinary work. For #10 use an explicitly authorized disposable MySQL instance with a fresh empty schema and limited test credentials. Never use the checkout’s configured MySQL server. The integration fixtures can drop tables. Set `DB_CONNECTION=sqlite` and `DATABASE_URL` to a fresh temporary SQLite file for the application, and use `HEADLESS_PM_TEST_MYSQL_URL` only for the explicitly disposable empty MySQL schema. Keep credentials out of evidence. Verify actual concurrency and transaction behavior on both engines. Compiled DDL is insufficient.

When Docker testing is authorized, use a unique test container with ephemeral storage, a random loopback port and no mounts from existing databases. Check readiness and the empty schema before the suite. Remove only that run's container afterward. If the test database is unavailable, record the missing evidence and continue other eligible cards.

During #13 and #14 keep the v1 development board reachable. Verify the current stdio bootstrap and its legacy calls before and after the change. The new scoped client must work against a separate disposable instance. Never switch live writers to test the new code.

For #15 exercise an isolated v2 project through MCP. A PM releases work, the orchestrator advertises models and reserves it, the intended child claims it and submits proof, independent QA rejects it, a correction is reviewed and a fresh session recovers the history. Check immediate idle, duplicate requests, stale claims, role isolation and human access to proof. Verify the supported transport list and flag unsupported adapters. The development board stays on v1 during these tests.

Finish only when all ten cards have verified outcomes, no unresolved claims remain and the #15 report links the end-to-end evidence. Otherwise report partial progress with precise blockers. A foreground session can continue across child completions. If the host terminates the session, resume from the board using the same prompt.
