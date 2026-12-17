# Headless PM v2 transition plan

**Status** — Proposed · 2026-12-17

**Integration branch** — `v2` · Keep separate from `main` until the release checklist passes and Timo approves the merge.

Headless PM should remember the work even when every agent session has ended. Codex and Claude Code decide when to run. Headless PM decides what each authenticated agent may do, supplies the context, and records the result. A new session should be able to continue without the previous chat or terminal.

## 0. Start with the README on `v2`

Create a new branch named exactly `v2` from the agreed stable `main` revision. **The first change on `v2` is a rewrite of the [README](../../README.md)**, with the accompanying changelog entry. Review that change before starting implementation. Target all subsequent transition work at `v2`. Keep the working v1 setup and its documentation available on `main` throughout development.

Write the README for someone connecting their first project today. Use it as the walkthrough that the pilot must eventually pass.

1. **Start with the product and its status.** Explain what Headless PM coordinates, who it serves, and which branch to use for a working installation. Label each v2 feature as planned, available for testing, or verified. Keep runnable instructions separate from design examples.
2. **Show how it works today.** Walk through the current API, dashboard, Python client, copied role files, PM release of pending work and waiting for the next task. Link to a preserved v1 quick start. Describe the limitations of each current MCP entry point.
3. **Show what changes in v2.** Follow one task through planning, implementation, rejection, correction and independent verification. Show the exact shared schedule prompt, an assignment and an idle result. Explain where instructions, work products and review evidence live.
4. **Give operators a setup and recovery path.** Cover server startup, identity provisioning, MCP connection, a manual test run, native scheduling in each client, monitoring, missed runs, pausing and rollback. Flag any step that cannot yet be tested.
5. **Give existing users a migration map.** Identify what they can keep, what to stop and when, and how to return to v1. Link here for rollout details.

**Exit check** — A reader can distinguish the working v1 path from the v2 proposal, explain who schedules and assigns work, and find the next step for their branch. Update the README with every milestone. Before release, repeat its setup from a clean environment on both clients.

## What changes

| Today | v2 direction |
|---|---|
| Agents register a role and seniority. Local role files tell them how to behave. | The server recognizes an identity, checks permissions and capabilities, then assigns a responsibility for this run. |
| Long-lived sessions, external tmux or polling setups, and a task request that can wait three minutes | Native scheduled runs request work once and exit when idle. No terminal supervisor or keep-alive prompt is required. |
| Separate task discovery and locking, followed by general status updates | One atomic claim and explicit actions validated by the server, including dashboard actions |
| Python client and multiple MCP implementations with different request formats | One MCP tool implementation over a shared Python API client, with a thin CLI for scripts and diagnostics |
| Frontend, backend, architect and seniority determine eligibility | PM, developer and QA define responsibility. Skills such as frontend, architecture and browser testing guide matching. |

Keep the REST API, dashboard, epic → feature → task hierarchy, documents, comments, mentions and history. Retain the local administration commands used by [start.sh](../../start.sh). Defer cloud execution, event triggers and provider-specific routing until the local workflow works reliably.

## A scheduled run

Configure the project, credentials and schedule once per agent installation. Use the same prompt in both clients.

> Connect to Headless PM and request one assignment. If idle, exit. Otherwise follow the assignment and repository instructions, record progress and evidence, then submit the result or report a blocker. End the run.

1. The server derives a stable identity from the credential. The client supplies a unique run ID and its available tools. A schedule grants no additional permissions.
2. The server checks authorized responsibilities, dependencies, priority and capabilities. It returns one claimed assignment or an immediate idle response. Overlapping runs cannot share a live claim.
3. The assignment includes the task, responsibility, versioned instructions, acceptance criteria, project context, relevant artifacts, previous feedback, allowed actions and claim expiry. Load larger documents on demand.
4. The agent records checkpoints, submits evidence or raises a blocker, then exits. The next eligible run can start in a fresh session. The server never depends on a chat transcript for recovery.

Use the local scheduling options documented for [Codex](https://developers.openai.com/codex/app/automations/) and [Claude Code](https://code.claude.com/docs/en/desktop-scheduled-tasks). Plan for the desktop app to be open and the computer awake. Test local MCP access, repository availability and unattended permissions from a real scheduled run in each client. A successful interactive connection alone is insufficient.

Native scheduling still checks for work periodically. Choose cadence per project by measuring idle runs, usage and time between handoffs. Show the last successful contact and flag missed runs. After downtime, the next run reads current server state without replaying every missed interval.

## Who decides what

| Responsibility | Work | Server-enforced handoff |
|---|---|---|
| PM | Clarify scope, split work, prioritize, define acceptance criteria and resolve blockers | Release a pending task only when its required inputs and dependencies are ready. Keep unclear work pending. |
| Developer | Design, implement, document and test | Submit the exact change and test evidence for QA. A rejected change returns with findings. |
| QA | Reproduce and verify the submitted change against each criterion | Pass with evidence or reject with reproducible findings. The implementation author cannot approve their own work. |

An operator can pin a responsibility to an identity or allow several. A PM can also work interactively. Frontend and backend are skills, and architectural work can be assigned explicitly. Retire junior, senior and principal as required routing inputs. Preserve the historical values for audit and compatibility.

**Example** — The PM releases “Cancel a pending invitation” with two criteria. The developer submits a change and passing tests. QA finds that an accepted invitation can still be cancelled and records the reproduction. A later developer run fixes that case. A different identity verifies both criteria against the new revision. The history retains both submissions and verdicts. Passing QA does not authorize committing, merging or deploying.

## Server and MCP design

These are proposed contracts. Start with a single project per existing deployment.

| Proposed tool | Effect |
|---|---|
| `get_assignment` | Claim one eligible item atomically or return idle. Retrying the same run ID returns its existing outcome. |
| `get_context` | Read scoped instructions, decisions, dependencies, checkpoints and evidence. |
| `report_progress` | Save a checkpoint and renew the current claim during active work. |
| `report_blocker` | Preserve the current stage, release the claim and put a decision in the PM queue. |
| `manage_backlog` | Let authorized PMs plan, prioritize, release and unblock work. |
| `complete_assignment` | Record the submission, release the claim and make the work eligible for QA. |
| `review_assignment` | Record a verdict against a specific submission and route it to completion or rework. |

### Rules that must survive a restart

- **Identity and permissions.** Bind credentials to server-managed identities. A caller-supplied agent ID, role, dashboard selection or capability cannot grant authority. Apply the same checks to every write path. Keep repository instructions and local permission boundaries in force.
- **Ownership.** Store the task, stage, run ID, owner, claim token and expiry together. Claim in one database transaction. A repeated mutation with the same request ID must produce one effect. Reject expired tokens and late writes after reassignment, even from the same identity.
- **Recovery.** On expiry, retain the last checkpoint and make the unfinished stage available again. Preserve work in progress separately from the claim. If a replacement cannot locate the change, surface a blocker instead of silently starting over.
- **Handoff.** Store an immutable revision or approved patch reference, base revision, test commands, results and known gaps. Verify that QA can retrieve the exact change from a fresh workspace. A local path alone is insufficient across machines. Changing the submission invalidates the previous verdict.
- **Independence.** Record contributing identities across retries and rework. Exclude them from QA for that task. If no independent reviewer is available, show the unmet requirement to the PM. A different provider can be an optional project policy.

## Implementation sequence after the README

Each milestone stays on `v2`. Advance when the exit check passes.

| Phase | Deliverable | Exit check |
|---|---|---|
| 1 · Establish the baseline | Capture v1 behavior in tests. Inventory deployed clients, external scripts and schedules. Map the [current routes](../../src/api/routes.py), [models](../../src/models/models.py) and [MCP tools](../../src/mcp/server.py). | Reproduce task creation, PM release, pickup, locking, status changes and idle behavior. Record discrepancies between transports. |
| 2 · Move decisions to the server | Add identities, grants, capabilities, versioned role instructions, assignments, checkpoints and review records. Centralize transition checks in the service layer. | Two simultaneous claims produce one owner. Unauthorized release, self-review, stale writes and direct status bypasses fail on SQLite and MySQL. |
| 3 · Consolidate clients | Extract the shared API client from the [Python helper](../../agents/client/headless_pm_client.py). Expose one MCP tool registry across supported transports and startup paths. Keep CLI compatibility for scripts. Provide one-click local MCP setup for Claude Code and Codex. | Contract tests cover required task fields, agent identity, current statuses, evidence and immediate idle responses. All supported MCP entry points advertise and execute the same tools. Verify setup, repeat setup and removal in both clients without overwriting existing connections. |
| 4 · Operate from the dashboard | Manage responsibilities and instructions, show ownership, expiry, blocked items, evidence, verdicts and recent runs. Replace unrestricted board moves with permitted actions. | An operator can diagnose a stalled handoff, reassign eligible work and change the next assignment without editing a local prompt. |
| 5 · Pilot native schedules | Use an isolated project and separate identities. Run manually first, then schedule Codex and Claude Code with the shared prompt. Swap client responsibilities during the pilot. | Complete a rejection and rework cycle across fresh sessions. Test an empty queue, duplicate start, interrupted developer, missed schedule and unavailable reviewer. No tmux or polling script is needed. |
| 6 · Prepare the release | Rehearse migration and rollback on copied data. Update onboarding, role guides and examples. Identify the owner of each remaining legacy integration. | Present the pilot results, migration report and completed technical checks for the merge decision. |

## Migration and rollback

Rehearse these steps in isolation on `v2`. After merge and release approval, cut over one opted-in deployment at a time. Retire obsolete loops, role-file installation and redundant MCP adapters only after their users have migrated.

1. **Prepare a recoverable baseline.** Inventory active locks, task counts by status, identities, external consumers and workspaces. Back up the database and configuration. Verify restoration on a separate instance. Keep the v1 application version available.
2. **Migrate additively.** Preserve task and agent IDs, hierarchy, comments, documents, evaluations and changelog. Propose developer capability mappings for frontend and backend. Review architect responsibilities and all privileged grants with the operator. Provision distinct credentials before enabling writes.
3. **Reconcile existing work.** Keep `pending` behind the PM gate, `created` ready for development and `dev_done` awaiting QA. Inspect `under_work` tasks with their owners before resuming. Preserve `qa_done`, `documentation_done` and `committed` milestones. Review legacy `evaluation` and `approved` records individually. Never infer fresh QA evidence from a status alone.
4. **Switch writers once.** Pause legacy workers and drain live claims. Reconcile counts, owners and artifacts. Enable v2 schedules only after disabling legacy writes for the same queue. Allow read-only comparison during the pilot.
5. **Roll back on lost work, duplicate ownership, bypassed approvals or inaccessible submissions.** Pause schedules, freeze writes and export the v2 change history and artifacts. Reconcile post-cutover changes against the verified v1 backup on a separate instance. Confirm counts, assignments and evidence before resuming v1. Keep unresolved items paused for an operator.

## Ready to merge into `main`

- [ ] A clean installation works from the rewritten README with both Codex and Claude Code.
- [ ] PM release, independent QA, rejection, rework and recovery pass through MCP and the dashboard. Legacy clients cannot bypass the rules.
- [ ] SQLite and MySQL migration and rollback rehearsals preserve history and account for every in-flight task.
- [ ] A fresh session can continue interrupted work and QA can access the submitted change without the developer's chat or workspace.
- [ ] The pilot records handoff delay, idle-run cost, failed runs, expired claims and duplicate assignments. The operator accepts the cadence and operating cost. No duplicate owners or self-approvals occurred.
- [ ] Upgrade notes identify breaking changes, supported CLI commands, retired workflows and the recovery procedure. No required consumer depends on a retired path.
- [ ] Timo reviews the pilot results and explicitly approves merging `v2` into `main`.

**Decisions for the pilot** — Choose the first project, the approved way to share uncommitted changes, schedule cadence and claim duration. Start with independent identities for implementation and QA. Decide after the pilot whether any project also requires different model providers.
