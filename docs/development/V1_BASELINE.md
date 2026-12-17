# v1 baseline for the v2 transition

Recorded 2026-12-17 against [main at 191061a](https://github.com/madviking/headless-pm/tree/191061a615cec89f122efa738f4d9684b0e924e6). This is the starting behavior for [phase 1](V2_TRANSITION_PLAN.md#implementation-order-and-checks). Keep this snapshot distinct from the current [branch status](../../README.md).

## Repeat the checks

From the checkout in an activated development environment with the test dependencies installed, run

```bash
API_KEY_HEADLESS_PM=fixture-only DB_CONNECTION=sqlite \
  python -m pytest -q tests/test_v1_task_baseline.py tests/test_v1_mcp_baseline.py
```

[Task tests](../../tests/test_v1_task_baseline.py) exercise the FastAPI router on a temporary SQLite file. The idle test advances a fake clock. [Transport tests](../../tests/test_v1_mcp_baseline.py) compare the Python client with JSON-RPC calls through the Streamable HTTP adapter using simulated upstream responses. No running deployment is needed. A passing characterization test can demonstrate a defect. Change those expectations when replacing the behavior.

## From backlog to review

1. A registered agent creates a task under a feature. The initial history entry is `pending → pending`. Registration and pickup both exclude it.
2. The PM moves the task to `created`. A developer sees the oldest unlocked task for their role at or below their level. Legacy `approved` also qualifies. QA sees unlocked `dev_done` work across roles and levels.
3. Pickup leaves the task unlocked. A separate lock records the owner and timestamp while retaining the current status. A subsequent lock returns 409. This sequential check gives no guarantee about concurrent claims.
4. The owner marks `under_work`, then `dev_done`. Leaving `under_work` releases the lock. The response can suggest another eligible task. QA can lock the submitted work, move it through `under_work` to `qa_done` and inspect its history.
5. Empty pickup waits up to 180 seconds, polling at five-second intervals. `timeout=0` or `simulate=true` checks once. Each returns JSON `null` on an empty queue.

**Gaps reproduced in tests.** A frontend junior can directly lock a pending senior backend task. Another registered developer can then release it and skip to `qa_done`, leaving that lock in place. A shared key plus a caller-supplied ID cannot establish independent QA.

**Recovery risk from source review.** [Stale lock cleanup](../../src/services/task_service.py) uses the agent's last contact with a 30-minute threshold. It clears the lock fields without changing the stage. An unlocked `under_work` task remains outside normal pickup. [Comments](../../src/services/task_management_service.py) append to task notes, which a later status update can overwrite. Preserve the current notes separately from the status history during migration.

## API and storage map

Paths are relative to `/api/v1`. See the [request schemas](../../src/api/schemas.py), [models](../../src/models/models.py) and [key checks](../../src/api/dependencies.py).

| Surface | Routes and records | Dependency to preserve |
| --- | --- | --- |
| [Context](../../src/api/public_routes.py) and [agents](../../src/api/routes.py) | Public GET `/context`, POST `/register`, GET `/agents`, DELETE `/agents/{id}` → Agent | External string ID and internal numeric ID. Re-registration refreshes contact and connection type, retaining the stored role and level. |
| [Planning](../../src/api/routes.py) | POST/GET `/epics`, POST `/features`, GET `/features/{epic_id}`, DELETE by ID → Epic, Feature | Hierarchy, counts, PM and architect creation workflows |
| [Tasks](../../src/api/routes.py) | POST `/tasks/create`, GET `/tasks` and `/tasks/next`, POST lock/comment, PUT status and DELETE by task ID → Task, Mention | Creation needs feature, title, description, target role, difficulty and branch. Complexity defaults to major. Create, lock and status take `agent_id` in the query. |
| [History](../../src/api/routes.py) and [changes](../../src/api/changes_routes.py) | GET `/changelog` and `/changes` → Changelog, Document | Old/new status, actor, notes and time. Changes requires `since` and `agent_id`. TaskEvaluation exists separately and carries no submission reference. |
| [Documents](../../src/api/document_routes.py) and [mentions](../../src/api/mention_routes.py) | `/documents` collection and item operations, `/mentions`, `/mentions/by-role`, `/mentions/{id}/read` → Document, Mention | Author, document or task links, mention recipients and read state |
| [Services](../../src/api/service_routes.py) | `/services/register`, `/services`, heartbeat and deletion by name → Service | Owner ID, ping URL and heartbeat are independent of task locks. |

## Client and transport differences at 191061a

- The [Python helper](../../agents/client/headless_pm_client.py) sends the expected task fields and query identity. It exits with code 1 on HTTP errors. The [dashboard](../../dashboard/src/lib/api/client.ts) submits status with a selected agent ID. Board moves must eventually use the same permission checks as every other write.
- [Stdio](../../src/mcp/server.py) advertises `register_agent`, `get_project_context`, `get_next_task`, `create_task`, `lock_task` and `update_task_status`. At baseline it omits required creation fields, puts the lock/status identity in JSON and advertises obsolete statuses. Its 30-second HTTP timeout is shorter than idle pickup.
- The other stdio tools are `create_document`, `get_mentions`, `register_service`, `send_heartbeat`, `poll_changes` and `get_token_usage`. Check document author, service owner and change polling identity before relying on them. Token usage is local. The server also lists six resources for tasks, agents, documents, services, activity and context.
- [Streamable HTTP](../../src/mcp/streamable_http_server.py) sends `skill_level` for pickup. A 400 can appear idle, and 422 lock/status responses can appear successful. Creation omits feature, branch and query identity. [HTTP](../../src/mcp/http_server.py) has similar mappings. The [stdio proxy](../../src/mcp/stdio_bridge.py) depends on those HTTP routes.
- [Simple SSE](../../src/mcp/simple_sse_server.py) from `start.sh` advertises pickup without handling it. [SSE](../../src/mcp/sse_server.py) also implements only registration and context. [WebSocket](../../src/mcp/websocket_server.py) calls handlers unavailable as instance methods. The [standalone bridge](../../agents/claude/headless-pm-mcp-bridge.py) lacks pickup parameters and hardcodes the writer ID.

## Scoped v2 transport support

The [manual scoped connection](../../README.md#connect-to-scoped-v2-mcp-manually) exposes one registry of role-scoped tools across two transports. The legacy entry points remain available for the v1 workflow.

| Entry point | Scoped v2 support |
| --- | --- |
| `python -m src.mcp.scoped stdio` | Supported with a per-process credential supplied by the host. |
| `python -m src.mcp.scoped streamable-http` | Supported on loopback at `/mcp/`. Uses the MCP SDK's stateless JSON responses with a credential on every request. |
| `setup/mcp_stdio.py`, `python -m src.mcp` and the one-click installer | Legacy v1 stdio. The installer uses a shared key. |
| `src/mcp/streamable_http_server.py` and `src/mcp/http_server.py` | Legacy v1 HTTP adapters. |
| `src/mcp/stdio_bridge.py` | Legacy stdio proxy for the v1 HTTP adapter. |
| `src/mcp/simple_sse_server.py` and `src/mcp/sse_server.py` | Legacy SSE adapters. |
| `src/mcp/websocket_server.py` | Legacy WebSocket adapter. |
| `agents/claude/headless-pm-mcp-bridge.py` | Legacy standalone bridge. |

## Consumer inventory and limits

A local checkout survey found eight copies under `headless_pm/headless_pm_client.py` or `headless/client/headless_pm_client.py`, with four distinct file hashes. All differed from the repository helper. Two script trees include role launchers, a tmux team launcher and board utilities. Inventory by behavior before retiring any entry point.

| Observed consumer | Migration check |
| --- | --- |
| Copied clients, role files and registration/pickup shell scripts | Preserve CLI arguments and JSON output. One variant filters for exact difficulty and `created`, falls back to listing tasks and can discard genuine QA work. |
| `pm_board.py` | Preserve status filters and task IDs for read-only reporting. |
| `triage_under_work.py` and `promote_qa_done.py` | These can requeue in-flight work or mark QA work committed. Pause writes before cutover and replace broad status changes with authorized actions. |
| Role launchers, notification hooks and `start_team_tmux.sh` | Identify the queue and operator, then stop legacy writers before the orchestrator takes over that queue. |

No direct Headless PM reference surfaced in the local Codex automation definitions, Claude scheduled-task instructions or user launch agent files checked. This survey establishes source dependencies only. Active deployments, indirect or remote schedules, owners, live locks and database counts still need confirmation per opted-in deployment. No workers or schedules were changed.
