# Headless PM

Headless PM gives developers, project managers and coding agents a shared record of work. When one session ends, the next person or agent can see which tasks are ready, who is working on them and what needs review. The REST API stores the backlog, comments, documents, mentions and status history. The dashboard shows the same project.

**Use [`main`](https://github.com/madviking/headless-pm/tree/main) for a working v1 installation.** Start with the [local walkthrough](#run-v1-locally) or see the [original v1 quick start](https://github.com/madviking/headless-pm/blob/191061a615cec89f122efa738f4d9684b0e924e6/README.md#-quick-start).

**`v2` is under development.** Today an agent can pick up a ticket, but a fresh QA session may still need the developer's terminal to find the change and its test results. The [v2 design](#how-v2-will-handle-the-same-task) makes that handoff part of the task. Codex and Claude Code decide **when to run**. Headless PM will decide **who can do what** and preserve the evidence between runs.

| On this branch | Status |
| --- | --- |
| v1 API and Python client from registration to QA pickup | Verified on local SQLite |
| [v1 lifecycle tests and comparison of the Python client with Streamable HTTP](docs/development/V1_BASELINE.md) | Verified with isolated tests |
| One-step MCP setup for Codex and Claude Code | Planned |
| Server-managed identities, permissions, instructions, atomic claims and checkpoints | Planned |
| Shared MCP tools, immediate idle result and independent review of a specific change | Planned |
| Dashboard actions for assignments, blockers, reviews and missed runs | Planned |
| Scheduled two-client pilot, migration and rollback rehearsal | Planned |

## Run v1 locally

Use a fresh directory, Python 3.11+ and a trusted local machine. This example uses a disposable SQLite database. Keep existing installations on their current configuration. The v1 API accepts shared keys and the dashboard exposes its configured key to the browser.

### 1. Start the API

```bash
git clone --branch main https://github.com/madviking/headless-pm.git
cd headless-pm
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r setup/requirements.txt
cp env-example .env
```

In `.env`, keep `DB_CONNECTION=sqlite`, set `DATABASE_URL=sqlite:///demo.db` and replace **both** `API_KEY` and `API_KEY_HEADLESS_PM` with the same fresh local key. Use `ENVIRONMENT=production` to disable the built-in development keys. Keep the file private.

```bash
python -m uvicorn src.main:app --host 127.0.0.1 --port 6969
```

Startup creates the tables. Check [database health](http://127.0.0.1:6969/health) and [REST API docs](http://127.0.0.1:6969/api/v1/docs). The health endpoint only tracks dashboards started by the API process. Check a separately started dashboard in the browser.

### 2. Open the dashboard

With Node.js 18+ and npm, open a second terminal in the checkout. Load only your own trusted shell configuration.

```bash
source .env
cd dashboard
npm install
NEXT_PUBLIC_API_URL=http://127.0.0.1:6969 NEXT_PUBLIC_API_KEY="$API_KEY_HEADLESS_PM" \
  npm run dev -- --hostname 127.0.0.1
```

Open [the board](http://127.0.0.1:3001) and watch the task move as you run the commands below. If requests return 401, check the key and restart the dashboard.

Alternatively, [`start.sh`](start.sh) can supervise the API, dashboard and simple SSE service together. Use it **instead of** the two startup commands, on a trusted network with a fresh database. It can bind services beyond localhost and reset a database it considers incomplete. Configure `SERVICE_PORT`, `DASHBOARD_PORT` and optional `MCP_PORT` in `.env`, then run `source .env` and `NEXT_PUBLIC_API_KEY="$API_KEY_HEADLESS_PM" ./start.sh` in the activated environment.

### 3. Connect a project

In a third terminal at the Headless PM root, set `project` to your own project directory. Choose a directory without an existing `headless_pm` installation for this first run.

```bash
source .venv/bin/activate
source .env
export API_KEY_HEADLESS_PM
export HEADLESS_PM_URL=http://127.0.0.1:6969
project=/path/to/your/project
mkdir "$project/headless_pm"
cp agents/client/headless_pm_client.py "$project/headless_pm/"
cp -R agents/client/team_roles "$project/headless_pm/"
cd "$project"
pm=headless_pm/headless_pm_client.py
python "$pm" context
```

The [Python client](agents/client/headless_pm_client.py) needs `requests`. Give each agent the URL and key in its environment, and load the matching [role file](agents/client/team_roles) as its instructions. For example, from the project root you can run `claude < headless_pm/team_roles/pm.md`. Review the copied paths, continuous polling and Git instructions against your project rules first. The client looks two directories above its containing folder for `.env`, so explicitly exporting the key avoids relying on the copy location.

### 4. Release one task and pick it up

Try the workflow manually in the same shell. On an empty database the first epic, feature and task each have ID `1`. Otherwise substitute the IDs returned by each command. The branch field records a name only.

```bash
python "$pm" register --agent-id planner --role pm --level senior
python "$pm" register --agent-id builder --role backend_dev --level senior
python "$pm" register --agent-id reviewer --role qa --level senior
python "$pm" epics create --name Membership --description "Manage access" --agent-id planner
python "$pm" features create --epic-id 1 --name Invitations --description "Manage invites" --agent-id planner
python "$pm" tasks create --feature-id 1 --title "Cancel a pending invitation" \
  --description "Cancel pending invites only. Preserve accepted invites." \
  --target-role backend_dev --difficulty senior --complexity major \
  --branch feature/cancel-invite --agent-id planner
python "$pm" tasks list --status pending
```

A new task is `pending` and stays out of normal pickup. The PM checks the criteria and dependencies, then releases it as `created`. **This is a team convention in v1.** The status endpoint accepts updates from other registered agents too.

```bash
python "$pm" tasks status 1 --status created --agent-id planner
python "$pm" tasks next --role backend_dev --level senior
python "$pm" tasks lock 1 --agent-id builder
python "$pm" tasks status 1 --status under_work --agent-id builder
```

Discovery and locking are separate. Check the returned task ID before locking it. Proceed only if `locked_by` is your agent. On a 409, request another task. Locking leaves the status unchanged, so mark it `under_work` explicitly.

For this demo, simulate the handoff. For real work, record a retrievable change reference, test commands, results and gaps in the task or a linked document before submitting.

```bash
python "$pm" tasks status 1 --status dev_done --agent-id builder --notes "Demo handoff only"
python "$pm" tasks next --role qa --level senior
```

Leaving `under_work` clears the lock. QA should now see the same task as `dev_done`. Registration and status updates can also return a `next_task` suggestion. The CLI's `tasks next` can wait up to **180 seconds** before returning `null`. To check the developer queue once, use the REST API directly.

```bash
curl -fsS -H "X-API-Key: $API_KEY_HEADLESS_PM" \
  "$HEADLESS_PM_URL/api/v1/tasks/next?role=backend_dev&level=senior&timeout=0"
```

### Where v1 MCP support ends

Use the Python client for the walkthrough. The [MCP implementations](src/mcp) differ in what they advertise and what reaches the API.

| Entry point | Current limitation |
| --- | --- |
| `start.sh` → `simple_sse_server.py` | Lists `get_next_task` but only handles registration and context. |
| `python -m src.mcp` → `server.py` | Task creation omits required fields. Lock and status put the agent ID in the body while REST expects a query parameter. The packaged `headless-pm-mcp` script points directly to an async function. |
| `http_server.py` and `streamable_http_server.py` | Send `skill_level` instead of `level` for pickup. A failed request can look like an empty queue. |
| `sse_server.py` | Advertises task operations its call handler does not implement. Both SSE variants send an unsupported `mcp_sse` connection type. |
| `stdio_bridge.py` | Needs the HTTP adapter's `/mcp/tools` routes. The simple SSE service lacks them. |
| `websocket_server.py` | Calls tool handlers that the base class defines as local functions, leaving dispatch incomplete. |
| [Standalone Claude bridge](agents/claude/headless-pm-mcp-bridge.py) | Uses a fixed `mcp-agent` identity for lock and status and can report success on failed writes. |

## How v2 will handle the same task

**Planned walkthrough.** The following prompt and examples describe the pilot. The v2 tools and response formats are proposals. Do not schedule them against a v1 queue.

Use this exact prompt for both clients.

> Connect to Headless PM and request one assignment. If idle, exit. Otherwise follow the assignment and repository instructions, record progress and evidence, then submit the result or report a blocker. End the run.

1. **Plan.** The PM releases “Cancel a pending invitation” once both criteria are clear. A pending invitation can be cancelled. An accepted one must stay accepted.
2. **Implement.** A scheduled developer run calls `get_assignment`. The server checks its credential, capabilities and dependencies, then claims one task. The developer saves a checkpoint and submits patch A with its base revision and test results.
3. **Reject.** QA retrieves patch A in a fresh workspace, accepts an invitation, then cancels it successfully. QA records the steps and the unexpected result against A.
4. **Correct.** A fresh developer run receives the finding, adds a regression test and submits patch B. A verdict on A cannot apply to B.
5. **Verify.** A reviewer who contributed to neither patch checks both criteria against B. The server keeps both submissions and verdicts. Passing QA grants no permission to commit, merge or deploy.

An illustrative rework assignment might look like this.

```json
{
  "task": 1, "responsibility": "developer", "run_id": "run-42",
  "instructions": "developer@3", "context": "membership/invitations",
  "criteria": ["Cancel pending invitations", "Preserve accepted invitations"],
  "artifact": "patch-A", "feedback": "Accepted invitations can still be cancelled",
  "actions": ["get_context", "report_progress", "report_blocker", "complete_assignment"],
  "claim_token": "<opaque>", "expires_at": "2027-01-15T10:30:00Z"
}
```

An empty queue returns immediately and the session ends.

```json
{"run_id": "run-43", "status": "idle"}
```

Headless PM will store versioned instructions, decisions, checkpoints, review findings and evidence. Repository rules still apply. Code lives in the repository or an approved patch store, with an immutable reference on the submission. If a replacement cannot retrieve the work, it reports a blocker for the PM.

### Pilot checklist · planned, unverified

1. **Isolate the server.** Start a dedicated instance with copied data and a separate workspace. The v1 startup steps only provide the baseline. Identity provisioning, v2 MCP configuration and claim recovery still need implementation.
2. **Connect manually.** Provision distinct PM, developer and QA credentials with minimum grants. Configure each client's MCP connection to the pilot instance. Check tool discovery, run the shared prompt once per identity and verify that an empty queue exits and a repeated run ID returns the same outcome.
3. **Schedule locally.** In [Codex](https://developers.openai.com/codex/app/automations/) create a standalone scheduled task for the local project. In [Claude Code Desktop](https://code.claude.com/docs/en/desktop-scheduled-tasks) choose a local scheduled task and the project folder. Use the same prompt and choose a cadence for each. Keep the machine awake and the apps open. Verify repository access, MCP permissions and artifact retrieval in real unattended runs.
4. **Monitor and recover.** Compare client run histories with the server's last contact, owner, claim expiry and checkpoint. Track idle cost and handoff delay. After a missed run, check connectivity and permissions, then request current work once. After expiry, resume from the saved checkpoint. Escalate missing work or a missing independent reviewer to the PM.
5. **Pause safely.** Pause both schedules and account for active claims before changing writers. Stop on duplicate ownership, lost work, inaccessible patches or bypassed approvals.

## Moving an existing project

**Stay on v1 during development.** Keep your queue, role files and workers running. Inventory scripts, schedules, active locks and workspaces. Back up the database and configuration and test a restore separately.

| At an approved cutover | What to do |
| --- | --- |
| Project history | Preserve IDs, hierarchy, comments, documents, mentions, evaluations and changelog. Reconcile counts and owners. |
| Roles and work in progress | Map frontend/backend to developer skills. Review architect and privileged grants manually. Keep pending work gated, `created` ready and `dev_done` awaiting QA. Inspect `under_work` with its owners. Preserve historical milestones without inferring review evidence. |
| Writers | Pause old loops, tmux workers and scripts, drain locks and reconcile artifacts before enabling v2 schedules. Retire copied prompts and adapters only after their consumers migrate. |

**Rollback** — Freeze writes and pause schedules. Export v2 history and artifacts, reconcile all new work against a separate restored v1 backup, then verify counts, owners and evidence before resuming the v1 application and workers. Leave unresolved tasks paused.

See the [transition plan](docs/development/V2_TRANSITION_PLAN.md) for phase checks, pilot decisions and release approval. [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
