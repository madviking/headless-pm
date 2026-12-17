# Headless PM v2 transition plan

**Revised 2026-12-17 · Integration branch `v2` · Pilot preparation**

A PM decides what work is ready. A separate orchestrator opens **one session** and launches a child only when the board has eligible work. The child gets its assignment from Headless PM through MCP. The board keeps enough information for a new session to recover without reading the old chat.

[Core build guide](CORE_BUILD.md) · [First orchestration session](FIRST_ORCHESTRATION.md) · [Current setup and v1 walkthrough](../../README.md) · [Baseline and migration inventory](V1_BASELINE.md)

## Where we are

The README landed first on `v2` at `dc8a66a`, followed by the reviewed v1 baseline at `1d9b3ee`. Keep `main` available for v1. The development board runs the v1 API on isolated SQLite. Its MCP tools support planning, explicit locks, status updates and documents. The branch also contains early v2 identity, task context and planning work. The live board does not enforce the proposed v2 contracts below.

The five-minute experiment demonstrated pickup and overlap handling, but idle checks opened redundant chats. Retire that experiment. Use native delegation and completion events in a single active session. When nothing is running or eligible, report idle and end. Resume explicitly from the board. No observer, tmux supervisor, timer or permanent background agent is required. Manual MCP participation remains supported.

## Four separate responsibilities

| Identity | Owns | Boundary |
| --- | --- | --- |
| PM | Scope, priority, dependencies, acceptance criteria, proof request, model requirements, release and blocker decisions | Cannot launch, dispatch or give private directions to workers. Changes go on the board. |
| Orchestrator | Advertise available models, select a compatible model, reserve work, launch and wait for children, reconcile execution history | Cannot plan, release, edit scope, implement, review or rate work. Receives only dispatch metadata. |
| Developer | Retrieve scoped instructions, implement, test, checkpoint and submit a change with proof | Cannot delegate, release work or approve contributions. |
| QA | Inspect the precise submission, verify criteria and proof, record findings, verdict and developer rating | Cannot implement corrections or review work it contributed to. |

Use separate identities and sessions for PM and orchestrator. Reject combined grants, including incremental changes. Assign each worker one responsibility per run. Filter MCP discovery and enforce the same checks in the service layer for REST, CLI, dashboard and every MCP transport. Restrict child launching to the orchestrator where the host permits it. Record any host limitation. A hidden tool or a prompt alone cannot enforce permissions.

## Two project switches

```ini
MODEL_CAPABILITY_ENABLED=true
PROOFS_ENABLED=true
```

These settings default to on and work independently. Identity, ownership, reviewer independence and history apply in all four combinations. The SQLite planning and context tests cover all four combinations. Submission and review checks still need the same coverage.

**Model capability.** The PM specifies the minimum capability and requested reasoning effort for a stage. Operators map available models to ordered capability levels. The orchestrator advertises what it can actually launch and chooses a qualifying model that supports the effort. Prefer the least expensive suitable option when cost is known. Surface an unmet requirement to the PM without silently downgrading. When disabled, omit the requirement and use an available authorized model. Record actual model use either way.

On `v2`, the PM plan supports separate developer and QA requirements. The [REST model check](../../README.md#match-models-for-a-released-stage) reads the requesting orchestrator's current session inventory and returns compatible options or a reason for no match. The orchestrator reports unmet requirements to the PM. Atomic reservation and actual execution attribution are later milestones. Historical skills, roles and seniority remain available for audit. Frontend and backend work can be described in the task.

**Proof.** The PM writes one plain-language requirement before release. The developer supplies a file or link with the submission. Headless PM checks presence when enabled, associates the reference with the submission and exposes it to QA and the human on the existing task. QA opens it, verifies that the human can retrieve it and judges it against the request. Report inaccessible proof explicitly. A changed submission needs fresh verification. When disabled, release and submission can omit proof. Keep ordinary acceptance criteria, test results and review records.

| Example task | PM asks for | Developer delivers |
| --- | --- | --- |
| Password reset | Show the mobile error state and desktop confirmation. | A link to both screenshots that the human can open. |
| Customer activity | Show the JSON produced for the agreed fixture and explain any missing customers. | A file containing the output and explanation. |

Reviewers decide whether the evidence is convincing. No proof formats, schemas, validators or project presets to maintain.

## One orchestration session

1. **Register.** Authenticate the orchestrator separately. Identify the host, provider, session, available slots, model IDs, capability mappings and supported reasoning efforts. Refresh idempotently and exclude stale sessions. Never advertise capacity that the host cannot supply.
2. **Reconcile.** Read current reservations, active children, submitted work and blockers. A new session resumes from durable state. Never start a second worker solely because the original chat is missing.
3. **Dispatch.** Headless PM checks PM release, grants, priority, prerequisites, reviewer independence and enabled requirements. Atomically reserve a stage for one eligible child. Return the assignment ID, role, model constraints and expiry. A reservation carries no worker authority.
4. **Launch.** Use a fresh child with its own identity and no inherited planning conversation. Supply only the assignment ID and generic bootstrap below. The server verifies the intended identity on claim and returns the role instructions, task, criteria, proof request, project context, precise references, prior feedback and allowed actions.
5. **Wait and record.** Wait for native child completion. Reconcile outcomes with the board and record the actual contribution. Recover a failed launch through reservation expiry. Dispatch eligible review or rework through the same path. Refer missing input, missing reviewers or incapable hosts to the PM.
6. **Stop.** End on idle, human decision or the pilot boundary. Do not launch an agent to discover whether work exists.

> Connect to Headless PM through MCP. Retrieve assignment <assignment ID>. Follow its instructions and the repository rules. Record progress, then submit your result or report a blocker. End this run.

For example, the PM releases “Cancel a pending invitation.” QA finds that submission A also cancels accepted invitations. QA records the failed case on A. The server returns the work for correction. A new developer produces B. An independent reviewer checks both outcomes against B. The human can open both proofs and see which model did each part. Only the PM changes the scope.

## Execution history and ratings

Keep a separate record for **each contribution**, including planning, dispatch, development, review and correction. A task may involve several models. The orchestrator reports what it launched. The server associates each contribution with the actor and retains previous attempts.

- Link task, stage or part, assignment, attempt, run, actor, orchestrator session when applicable, submission and proof. Include start and finish times, outcome and a concise contribution summary.
- Distinguish requested capability and effort from observed provider, model and reasoning. Store tokens and cost only when measured. Unknown values stay unknown. A retry of the same event cannot create another contribution.
- QA rates the developer's contribution on a 1–5 scale with an optional explanation. Tie the rating to the exact execution and submission. Human satisfaction is separate and optional. Preserve reviewer identity, complexity and sample size. A score never substitutes for the verdict.
- Extend existing task views with proof, model history and ratings. Show first-pass results, rework and measured cost per verified task. Keep unrated work out of score averages. Start with descriptive statistics. No automated routing by subjective score.

## Proposed MCP and server contracts

| Operation | Scope |
| --- | --- |
| `manage_backlog` | PM defines, releases, blocks and unblocks work through versioned writes. |
| `register_orchestrator`, `reserve_assignment`, `record_execution` | Orchestrator refreshes inventory, reserves one eligible stage or receives idle, and reports its own launches and outcomes. |
| `get_assignment`, `get_context` | Intended child claims the reservation and reads only its assignment and permitted references. |
| `report_progress`, `report_blocker` | Save a checkpoint and renew the claim, or release it and preserve the stage for a PM decision. |
| `complete_assignment`, `review_assignment` | Submit a retrievable change or record an independent verdict and rating against that submission. |

Persist task, stage, run ID, owner, token and expiry transactionally. Reusing the same request ID returns its original outcome. Reject expired, reassigned or late writes even from the same identity. Preserve unfinished work and checkpoints on expiry. Flag missing artifacts instead of guessing. Record every contributor across retries. A verdict on an earlier submission never transfers to a later revision. Passing QA grants no Git or deployment permission.

## Implementation order and checks

Numbers refer to this project's development board. Dependency order takes precedence over numeric ID.

The [core build](CORE_BUILD.md) finishes at the phase 3 acceptance check. At each handoff the orchestrator reconciles work, asks a separate PM to evaluate releases when due and continues through eligible assignments. A child finishing or a queue with no released development tasks is insufficient to declare completion. Keep phases 4–6 separate from the core decision.

| Phase | Board work | Exit check |
| --- | --- | --- |
| 0–1 · Baseline | #1–3 preserve v1 documentation and characterize the API and MCP differences. Keep the README current. | A new user can distinguish the working v1 path from a proposed v2 operation. |
| 2 · Decisions and eligibility | #4–6 cover identity, context and PM planning. #29 adds the separate orchestrator and inventory. #30 replaces skills. #31 adds the proof request. | No cross-role authority. Published instructions remain versioned. Both switches work independently. |
| 2 · Ownership and handoff | #7 reserves and claims. #8 recovers lost workers. #32 records executions. #9 binds proof, ratings and verdicts. #10 verifies the phase. | Two simultaneous dispatches yield one owner. Unauthorized writes, stale claims and self-review fail on SQLite and MySQL. |
| 3 · Clients | #11–15 cover one-click setup, hierarchy tools, shared Python client, CLI compatibility and a single scoped MCP registry. | Test actual calls on every supported transport, repeat installation, removal, identity, idle and denied writes. Retain administration commands used by start.sh. |
| 4 · Existing dashboard | #16–19 and #33 add controls, execution history, proof access and rating summaries to current views. | A human can inspect the proof, diagnose a stalled handoff and reconcile metrics with individual executions. |
| 5 · Native delegation | #20–23 run an isolated single-session pilot in Codex and Claude Code. Record support and gaps on macOS, Linux and Windows. | Demonstrate idle without launches, duplicate start, interrupted worker, unavailable model or reviewer, rejection, rework and fresh-session recovery. Verify native waiting and permissions. Document manual fallback. |
| 6 · Release | #24–28 rehearse migration and rollback and present the results to Timo. | Clean onboarding, retained history, verified restore and explicit release decision. |

## Migration and rollback

1. Inventory clients, roles, external scripts, timers, active locks, workspaces and status counts. Back up configuration and data. Restore a separate copy before changing writers. Retain the v1 application.
2. Migrate additively on copies of SQLite and MySQL. Preserve IDs, hierarchy, comments, documents, evaluations, submissions and history. Review privileged grants explicitly. Route missing model requirements and proof requests for PM review. Never invent historical proof, ratings or model use.
3. Keep `pending` gated, `created` ready for development and `dev_done` awaiting QA. Inspect `under_work` with its owners. Preserve `qa_done`, `documentation_done` and `committed`. Review `evaluation` and `approved` individually.
4. Drain legacy writers before enabling orchestration for a queue. Reconcile counts, owners and artifacts. Keep read-only comparison available. Retire integrations only once their users have migrated.
5. On lost work, duplicate ownership, bypassed approvals or inaccessible submissions, stop dispatch and freeze writes. Export v2 history and artifacts, reconcile against the verified v1 backup on a separate instance and verify counts, owners and evidence before resuming. Leave unresolved work paused.

## Ready to merge into main

- [ ] Repeat onboarding from a clean README installation with both clients. Document platform gaps, upgrade steps, retired workflows and remaining integration owners.
- [ ] Verify all four roles, both switches, proof delivery, ratings, rework and recovery through MCP and the dashboard. No legacy write bypasses.
- [ ] Demonstrate migration and rollback on both databases and account for every in-flight task.
- [ ] Recover the exact change from a fresh workspace without a developer's chat. Compare handoff delay, failed launches, expiries, duplicate ownership, rework and measured usage.
- [ ] Timo reviews the evidence and explicitly authorizes merge and each deployment cutover.
