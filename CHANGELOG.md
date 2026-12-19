# Changelog

All notable changes to this project are documented in this file.

This changelog follows a simple, human-curated format grouped by date and change type. Prefer clear, user-facing summaries over raw commit messages. Mark breaking changes explicitly.

## 2026-12-18

- Documentation
  - Updated the [v2 transition plan](docs/development/V2_TRANSITION_PLAN.md) with the daily-use assessment, proposed backlog, evidence preservation, migration and rollback checks, and acceptance on a real project copy. All proposed work remains pending.
  - Updated the [orchestration guide](README.md#start-an-orchestration-session) with a launch prompt, role and model selection, independent review, recovery and results from the dashboard build. Clarified when to use shared v1 or scoped v2 MCP.
- Changed
  - Added a scoped Overview with linked registration, worker, verified task, committed task, blocker and service counts from the corresponding dashboard views. Legacy Overview keeps its task and service summaries without estimated trends.
- Fixed
  - Isolated optional query Devtools loading from legacy dashboard sign-in and hydration.

## 2026-12-17

- Added
  - Added server-permitted v2 task planning actions with revision checks, preserved notes on conflicts and refreshes, and recovery guidance on stalled or rejected handoffs.
  - Added a shared v2 run trace in Agents and Analytics with linked attempts, review handoff timing, task proof and run-level spend coverage.
  - Added scoped Analytics comparisons for observed models, first-pass outcomes, corrections, QA scores and measurement coverage, with filters and links to task proof.
  - Added scoped System Health diagnostics for workflow readiness, expired ownership and recorded service availability.
  - Added a scoped v2 Agents page for current assignments, orchestrator inventory, and filterable attempt history with links to independent reviews and proof.
  - Added scoped task history with assignment expiry, blockers, execution settings, independent verdicts and proof access from linked attempts.
  - Added scoped model performance data for first-pass outcomes, rework, QA ratings, measured usage and verified-task cost with links to the contributing attempts.
  - Added read-only v2 project and task views for operator grants, versioned instructions, model requirements and proof requests, with independent switch states and saved information visible.
  - Added a bounded, role-scoped dashboard read for orchestrator capacity, live claims, expired holds and attempt history with contribution IDs.
  - Added scoped v2 dashboard sign-in and task plan reads using the operator’s existing identity and grants.
  - Added manually configured, credential-scoped v2 MCP over stdio and Streamable HTTP for PM planning, dispatch, recovery, assignment claims, proof submission and independent review. The one-click connection continues to serve v1.
  - Added a typed Python client for credential-scoped v2 planning, assignment, proof and execution operations.
  - Added assignment-scoped v2 submissions and independent QA verdicts with retained change references, proof, results and developer ratings. Rejected work returns for correction and each new submission requires its own review.
  - Added credential-scoped v2 execution history for PM planning, dispatch, developer attempts, corrections and QA. Reports keep observed models and optional measured usage separate from dispatch choices and preserve contributions across retries and recovery.
  - Added v2 assignment checkpoints, renewable worker leases and REST reconciliation of expired launches and interrupted workers. Resumed work retains its stage and checkpoint. Missing artifacts and worker blockers go to the PM for a decision.
  - Added atomic v2 assignment reservation and identity-bound claims through REST. Dispatch retries return the original result, including idle, and an eligible worker can read its scoped context after claiming.
  - Added plain-language proof requests to v2 PM plans and eligible task context. `PROOFS_ENABLED` defaults to on and requires a request at release independently of model matching.
  - Added optional PM capability and reasoning requirements per developer and QA stage. The credential-scoped orchestrator can check its available models and see why a requirement has no match.
  - Added an exclusive v2 orchestrator grant and credential-scoped REST inventory for launchable models, supported reasoning efforts and available concurrency. Session refreshes renew a five-minute lifetime.
  - Added credential-scoped v2 planning with priority, prerequisites, release readiness, revision checks and blockers. Legacy writers reject changes to managed tasks and protected prerequisites.
  - Added versioned v2 role instructions, server-managed skills and a read-only task context endpoint with acceptance criteria and references.
  - Added local provisioning and revocation for v2 credentials, with server-managed identities and responsibility grants exposed through the v2 identity endpoint. Existing v1 agent IDs and client workflows are preserved.
  - Captured v1 task handoffs, idle polling and differences between the Python client and Streamable HTTP MCP in [baseline tests and a migration inventory](docs/development/V1_BASELINE.md).
  - Added [one-click MCP setup](README.md#connect-codex-and-claude-code-in-one-step) for Codex and Claude Code on `v2`. It checks the running local API, keeps keys in the checkout and preserves existing connections.
  - Added stdio MCP tools to list and create epics and features so a PM can build a project backlog without switching clients.

- Changed
  - Rebuilt System Health around work readiness, role-specific diagnostics and direct assignment links. Refresh reports cleared issues and dates the last snapshot when current data is unavailable. The legacy view shows service observations.

- Fixed
  - Scoped planning drafts stay private to the active PM session across tabs and remain available after same-session reloads and conflicts.
  - Scoped task detail preserves historical verdicts and proof access when a saved review has no developer rating.
  - System Health reports a claimed assignment with a missing worker lease as unknown and shows no worker expiry time.
  - Long orchestrator provider names wrap within the Agents inventory card on narrow screens.
  - Restored automatic v1 dashboard reads for explicitly opted-in loopback installations using an existing server-side key. Legacy writes still require entering a key.
  - Scoped task history shows the independent reviewer once they claim the review, while the verdict remains pending.
  - The legacy dashboard enables sign-in only after JavaScript loads and keeps its API key out of native form submissions.
  - The typed Python client can claim and reread review assignments when proof collection is disabled and the PM omitted a proof request.
  - Python client calls propagate HTTP and connection failures. The standalone CLI still reports those failures with its existing diagnostics and exit code.
  - Notes-only v2 checkpoints retain the saved artifact and its original provenance across retries. Expired assignments with saved artifacts require an access check before redispatch.
  - HTTP and Streamable HTTP MCP now send the registered agent in the query for task lock and status calls, and surface rejected writes as errors.
  - Stdio MCP task operations now use the registered identity and v1 task fields, report failed calls as errors and return immediately on an empty queue.
  - Corrected stdio resource reads, document authorship, mentions, service ownership and change polling for the current API.

- Breaking Changes
  - Remove the dashboard’s `NEXT_PUBLIC_API_KEY` setting. The [dashboard setup guide](dashboard/README.md) covers v1 key entry, optional private automatic reads and v2 configuration.
  - With the default v2 proof setting, releasing a pending plan requires a nonblank `proof_request`. Save the request on the plan before release, or set `PROOFS_ENABLED=false` for projects that allow releases without one.
  - Experimental v2 task context no longer accepts skill lists or returns skills, legacy role or difficulty. Remove `required_skills` from context JSON and use PM model requirements in place of `set-identity-skills`. Historical records and the v1 contract are preserved.
  - Stdio `create_task` now requires `feature_id`, `branch`, `target_role` and `difficulty` alongside title and description. Replace the former `role` and `skill_level` fields and refresh cached tool schemas. The REST API and Python CLI are unchanged.
  - Register before using identity-dependent tools. Supply `since_timestamp` to `poll_changes`, omit `status` from `send_heartbeat` and use a v1 document type such as `update` instead of `note`.

- Documentation
  - Added a [core build guide](docs/development/CORE_BUILD.md) for continuing across handoffs, independent reviews and scoped corrections with separate PM release decisions.
  - Revised the [transition plan](docs/development/V2_TRANSITION_PLAN.md) around a dedicated orchestrator, model requirements, proof files or links, and per-contribution ratings. Added a [first-session guide](docs/development/FIRST_ORCHESTRATION.md) for the existing v1 board.
  - Explained how [task context and targeted documentation](README.md#documentation-belongs-with-the-task) can reduce repeated searches and how to compare token usage across a complete handoff.
  - Made MCP the primary connection in the [v2 README](README.md#why-v2-exists) and explained how child sessions, server-assigned responsibilities and independent QA will let work continue across sessions.
  - Added the [Headless PM v2 transition plan](docs/development/V2_TRANSITION_PLAN.md). Work on the separate `v2` branch starts with a README rewrite and proceeds through an orchestration pilot, migration and release review.
  - Rewrote the [README](README.md) with a working v1 task walkthrough, current MCP limitations and a separate guide to the planned v2 handoff, pilot and rollback.

## 2026-02-04

- Changed
  - Dashboard Task Management board now uses full-width layout on large displays to show more Kanban columns at once.
  - Reduced minimum Kanban column width so the full board fits more comfortably on wide screens.
- Fixed
  - Dashboard `/agents` page no longer errors due to type-only imports being treated as runtime imports.

## 2026-02-01

- Added
  - New task status `pending` to allow PMs to control when tasks become eligible for pickup (`pending → created`).
  - Migration script for MySQL installs that enforce ENUM values on task/changelog statuses: `migrations/add_pending_status.py`.
  - Backfill script to move existing unstarted tasks from `created` to `pending`: `migrations/backfill_created_to_pending.py`.
  - Python client now supports `tasks list` (with status/role filters) to view backlog tasks, including `pending`: `agents/client/headless_pm_client.py`.
- Documentation
  - Updated PM agent instructions to reflect the `pending → created` promotion step.
- Fixed
  - Fixed MySQL `changelog.old_status/new_status` inserts failing with “Data truncated” by persisting `TaskStatus` values (e.g. `pending`) instead of enum names (e.g. `PENDING`).
  - API now returns an actionable error if MySQL ENUM columns reject `pending` (points to `migrations/add_pending_status.py`).
  - Fixed `migrations/add_pending_status.py` MySQL ENUM parsing and added case-aware support for uppercase legacy schemas (adds `PENDING` where required).
  - Dashboard now surfaces API error `detail` messages for task status updates (helps diagnose 404s like missing task/agent).
  - Dashboard prevents task moves when the selected agent ID is stale/unregistered (clears localStorage and prompts to select a valid agent).
  - Dashboard Task Management epic filter now lists epics from the API instead of hardcoded placeholders.
  - Dashboard Task Management epic filter now filters tasks by the selected epic.
  - Dashboard now sends a default dev API key when `NEXT_PUBLIC_API_KEY` is unset (development only), preventing “empty dashboard” when the API auth middleware is enabled.
  - Playwright regression test covering the Task Management epic filter options.

## 2025-10-17

- Added
  - start.sh `--kill`/`-k` flag: interactively frees busy ports (6969 API, 6968 MCP, 3001 Dashboard) with confirmation before terminating listed processes.
- Changed
  - Startup supervisor made robust: removed fragile log pipes so real child PIDs are tracked; added `trap ... EXIT` for reliable cleanup; resilient `wait` so one child exiting doesn’t kill the others; skips starting a service if its port is busy and `--kill` isn’t used.
- Fixed
  - Resolved premature shutdown where services exited after launch due to parent script exiting and SIGHUP propagation; accurate PID tracking prevents orphaned pipes and early termination.
- Documentation
  - README updated with `./start.sh` usage (`--kill`), port-conflict guidance, dashboard notes, and troubleshooting steps for EADDRINUSE and Node 18+ requirements.

## 2025-10-16

- Added
  - UV packaging integrated and coordinated with MCP SDK v1.15.0 to ensure compatibility and reliable development flows (6241c14).
- Changed
  - Improved test reliability to consistently reach 100% on the current suite (6241c14).
  - Updated project `uv` configuration/format where applicable (5229536).
- Fixed
  - macOS ARM64 packaging: resolved `pydantic-core` mismatch and stabilized async tests (5229536).

## 2025-07-30

- Documentation
  - Added example dashboard environment file to simplify local setup (913c62a).

## 2025-06-28

- Fixed
  - Added missing dashboard `lib` directory from `new-runners` branch (e53ef6b).

## 2025-06-25

- Added
  - New services to run refactored routes; tests updated to simulate delay/wait behavior (0bae0b0).
- Changed
  - API now handles “waiting when no tasks exist”; clients can request the next task and wait longer as needed (0bae0b0, 66b0dbb).
  - Team roles restructured into subfolders; improve continuation prompts; clarify API authentication; expand docs and agent descriptions (66b0dbb, 6621ff4).
  - Setup improved for multiple architectures; increased test coverage (f87357d).
  - Improved task timeline visuals/behavior (318d327).
- Fixed
  - Edge cases where the next task was not assigned; better handling of stale locks (d7b1ab9).
  - Analytics page issues in the dashboard (d45ea5f).
  - General dashboard fixes (dd73b8e).
- Breaking Changes
  - Team roles moved into subfolders; update any hardcoded paths and initial prompts that reference them (66b0dbb).
  - Polling strategy changed: API performs the waiting; adjust clients and automation to call the next-task endpoint and allow long waits (66b0dbb).

## 2025-06-24–23

- Changed
  - Dashboard polling improvements and README screenshot updates (45ec56e).
- Documentation
  - Dashboard README updates, including the ability to disable services by leaving ports unset (ae9879b).

## 2025-06-19–18

- Added
  - Next.js Web Dashboard foundation and subsequent updates, including Epics (0d0c5e0, d3d15d8, b9c0016).
  - Python CLI helper `headless_pm_client.py` with comprehensive commands and `--help` (70fcd6c).
  - MCP server for natural-language commanding and a Claude Code installation script (70fcd6c).
- Changed
  - Simplified workflow: no longer routes through PM; agent registration now returns all mentions and the next task (cd6c425).
  - Improved continuous operation and service health checks; additional dashboard columns and test scripts (db4fa97, b4f9dbb).
  - Better status handling and improved initial/continuation prompts (bc63a38, 6621ff4).
- Removed
  - Deprecated/evaluate endpoint removed to reduce confusion (3223e2c, cd6c425).
- Fixed
  - MySQL column type generation issue corrected (1639f0f).
- Breaking Changes
  - One-time database reset required: older installations needed to drop tables prior to this sequence of changes (70fcd6c).
  - Evaluate endpoint removed; update any clients/scripts depending on it (3223e2c, cd6c425).

## 2025-06-16

- Initial Release
  - First public version of Headless PM enabling document-based coordination between LLM agents working on the same codebase (b8a8052).

---

Maintenance guidelines

- Categorize entries under: Added, Changed, Fixed, Removed, Deprecated, Security, Documentation, and Breaking Changes (when applicable).
- Prefer grouped, user-facing summaries rather than duplicating raw commit messages.
- When a change is potentially breaking, mark it under “Breaking Changes” with migration/upgrade notes.
- Keep sections grouped by date until version tags are introduced. If tags are added later, switch to version-based headings (e.g., v0.5.0 – YYYY-MM-DD).
- Update this file in the same pull request/commit that introduces the change.
