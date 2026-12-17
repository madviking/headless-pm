# Headless PM

Headless PM coordinates work across coding agents. **The project should remember everything the team needs. Each agent should start with only what it needs for one assignment.**

On `v2`, **MCP (Model Context Protocol) is the primary way agents connect.** Codex and Claude Code share a backlog, so a PM can plan in one client, a developer can implement in another, and QA can verify the result in a fresh session.

[Try MCP on `v2`](#connect-codex-and-claude-code-in-one-step) · [See the planned handoff](#how-v2-will-handle-the-same-task) · [Run stable v1 on `main`](#run-v1-locally)

## Why v2 exists

In v1, we worked hard to keep agent sessions alive. A long-running session knew where the relevant code lived, which decisions the team had made and what the last test run showed. When it ended, the next agent often had to reconstruct that context from chat, project documentation and a task marked `dev_done`.

V2 moves that knowledge into the project and gives each run a narrower focus. A good handoff lets the developer close their terminal and lets QA start with **what was promised, which change to test and what the developer already checked**. The rest of the project history stays available on demand.

### Documentation belongs with the task

Suppose the task is “Cancel a pending invitation.” The PM finds the rule in the membership guide once and links the exact section to the task. Each participant needs a different part of the story.

| Who | What they need to start |
| --- | --- |
| Orchestrator | Released assignment ID, responsibility, model requirements and available capacity |
| PM | The user request and the rule that accepted invitations must stay accepted |
| Developer | Both acceptance criteria, the relevant guide section and pointers to the invitation handler and tests |
| QA | The criteria, the submitted change and how to reproduce both cases |
| Developer after a failed review | The affected revision, the failing steps and the expected result |

Keep the rule in the guide. Record the decision and a precise reference on the task. An agent can open that section, follow related references if needed and flag a stale link. This avoids asking every new session to scan the entire docs directory to rediscover one rule. Repository instructions still apply.

### Doesn’t this just burn more tokens?

**A short handoff can save tokens by replacing repeated searches.** In the invitation example, three separate runs might each read the planning discussion and search several guides. With the rule and its source attached to the task, all three can go straight to the relevant section. The developer can focus on the code and QA can look for cases the developer missed.

Tool calls, handoffs and idle runs also consume tokens. For a small, self-contained fix, that overhead can outweigh the savings. The useful comparison is **total tokens per verified task**. We haven’t measured the net savings yet.

### What changes in the workflow

| Decision | v1 | v2 design |
| --- | --- | --- |
| When does an agent run? | A session stays open and waits for work, often with a polling script or tmux. | One orchestrator session launches fresh workers for eligible assignments and waits for completion. An idle session ends without launching a worker. |
| Who does what? | Each agent registers a role and seniority and follows a local role file. | Headless PM recognizes the agent, checks its permissions and assigns a responsibility for this run. |
| What makes a handoff complete? | The team follows instructions to update status and record notes. | The server checks ownership, collects a proof file or link when enabled and ties the verdict to a specific submission. |

The **PM** defines and releases work on the board. A separate **orchestrator** registers the models it can launch, selects a suitable model and records each contribution. It passes the assignment ID to a fresh **developer** or **QA** session. Workers retrieve instructions directly through MCP. Contributors cannot review their own changes.

The [v2 planning API](#plan-and-release-a-task-with-a-v2-credential) uses two independent settings, both on by default. `MODEL_CAPABILITY_ENABLED` applies the PM's minimum capability and reasoning effort to model matching. `PROOFS_ENABLED` requires a plain-language proof request at release. The [transition plan](docs/development/V2_TRANSITION_PLAN.md) covers proof delivery, review and ratings.

### Why MCP is the primary connection

With the v1 Python client, each agent had to learn shell commands and interpret their output. MCP lets Codex and Claude Code discover the same operations and required inputs directly from Headless PM. Today those operations include creating a task and locking it. The goal is for either client to ask for its next assignment with the same short prompt, even after an operator changes its responsibilities on the server.

## What you can use today

**`v2` is under development.** The one-click MCP setup uses the v1 REST API and explicit registration and locking. The manual scoped MCP path supports server-assigned work on isolated v2 boards. Unattended handoffs still need pilot verification.

Use the dashboard to see the project and the Headless PM CLI for administration, diagnostics and existing scripts. Agents using MCP can skip copying the Python client and role files into each repository.

| On this branch | Status |
| --- | --- |
| [One-click local MCP setup for Codex and Claude Code](#connect-codex-and-claude-code-in-one-step) using the v1 API | Available for testing on `v2` |
| [Server-managed identities and responsibility grants](#provision-a-v2-identity-locally) | Available for testing on `v2` |
| [Credential-scoped orchestrator inventory](#register-an-orchestrator-session) | Available for testing through v2 REST |
| [Versioned instructions and task context](#configure-v2-task-context-locally) | Available for testing on `v2` |
| [Credential-scoped PM task planning](#plan-and-release-a-task-with-a-v2-credential) | Available for testing on `v2` |
| [Per-stage model requirements](#match-models-for-a-released-stage) | Available for testing through v2 REST |
| [Identity-bound assignment reservations and claims](#reserve-and-claim-a-v2-assignment) | Available for testing through v2 REST |
| v1 API and Python client from registration to QA pickup | Verified on local SQLite |
| [v1 lifecycle tests and comparison of the Python client with Streamable HTTP](docs/development/V1_BASELINE.md) | Verified with isolated tests |
| [Role-scoped assignment tools over stdio and Streamable HTTP](#connect-to-scoped-v2-mcp-manually) | Available for testing with disposable boards and provisioned credentials |
| Orchestrator inventory, execution history, proof and ratings in the existing dashboard | Planned |
| Cross-client orchestration pilot, migration and rollback rehearsal | Planned |

## Connect Codex and Claude Code in one step

The installer registers the local Headless PM MCP server with either or both clients. It uses the [Codex CLI](https://developers.openai.com/codex/mcp/) and [Claude Code CLI](https://code.claude.com/docs/en/mcp) to save the connection. After setup, the agent calls Headless PM tools directly over stdio.

### Start a local test API

If your test API is already running from this `v2` checkout, [connect your clients](#register-the-mcp-server). Otherwise, use Python 3.11+ in a dedicated `v2` checkout with a disposable database. Run these commands from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r setup/requirements.txt
cp -n env-example .env
```

In the test checkout’s `.env`, set `DB_CONNECTION=sqlite`, `DATABASE_URL=sqlite:///mcp-demo.db` and `SERVICE_PORT=6969`. Set `API_KEY` and `API_KEY_HEADLESS_PM` to the same fresh local key and `ENVIRONMENT=production` to disable development keys. Keep the file private. Leave this API running.

```bash
python -m uvicorn src.main:app --host 127.0.0.1 --port 6969
```

### Register the MCP server

Install the client CLIs you want to connect. With both installed, double-click [Connect MCP.command](setup/Connect%20MCP.command) on macOS or run the following in a second terminal at the same checkout.

```bash
source .venv/bin/activate
python setup/connect_mcp.py
```

The installer checks the API with an authenticated read, then registers `headless-pm` in **both clients' user settings**, available across projects. Both use the same local queue and v1 key. The launcher reads the key from this checkout's `.env` when it starts. Only the interpreter and script paths go into the registrations. Keep the checkout in place and the API running on `127.0.0.1` at `SERVICE_PORT` (default `6969`). Setup never starts workers or schedules.

- **Preview or select a client.** Add `--dry-run` to preview the commands without checking the API or writing settings. Use `--client codex` or `--client claude` for one client.
- **Check the connection.** Open a fresh session in each trusted project. Use `/mcp` to find `headless-pm`, then ask “Call Headless PM's `get_project_context` and show the project name.” For a task check, register a distinct agent in each session and call `get_next_task`. Stdio checks once. A returned task still requires a separate lock.
- **Recover.** Run `python setup/mcp_stdio.py --check` to diagnose a missing dependency, wrong key or unavailable API. Rerunning setup skips matching entries and preserves conflicting ones. If one CLI fails, the other may already be configured. Check for project settings that shadow the user entry.
- **Remove.** Run `codex mcp remove headless-pm` and `claude mcp remove --scope user headless-pm` for the entries you installed. Remove them before moving the checkout or switching it back to `main`.

In isolated tests, both client CLIs passed setup, repeat setup and removal. The MCP SDK launched each saved configuration and exercised the original 12 tools and six resources against a local SQLite API. We used the four additional planning tools below to load this project's transition plan through MCP. Desktop sessions, unattended access and separate v2 credentials still need pilot verification.

### Try a handoff through MCP

Use a disposable queue and a separate session for each participant. Ask your client to call `get_project_context` first and check the project name. The following steps use the tools available today. For a larger project, save the plan with `create_document` and link each task to its feature.

1. **PM** — Call `register_agent` as `planner` with role `pm`. Check `list_epics` and `list_features`. Use `create_epic` and `create_feature` if needed. Create “Cancel a pending invitation” with `create_task`, the returned `feature_id`, description “Allow cancellation only while pending”, `target_role=backend_dev`, `difficulty=senior` and `branch=feature/cancel-invite`. The branch name is just a task field. Check the pending task at `headless-pm://tasks/list` and release it with `update_task_status` set to `created`.
2. **Developer** — Register as `builder` with role `backend_dev` and `skill_level=senior`. Call `get_next_task`, confirm the task ID and call `lock_task`. After a successful lock, use `update_task_status` to mark it `under_work`. For this demo, set it to `dev_done` with notes saying “Simulated handoff only”. For real work, include the change reference, test results and any gaps.
3. **QA** — Register as `reviewer` with role `qa`. Call `get_next_task` and check that the same task appears. Read its notes through `headless-pm://tasks/list`. Today the reviewer depends on what the developer put in those notes. The [planned workflow](#how-v2-will-handle-the-same-task) ties each review to a retrievable submission.

## Connect to scoped v2 MCP manually

Use a disposable v2 API and [provision a separate credential](#provision-a-v2-identity-locally) for the PM, orchestrator, each developer and each reviewer. `get_identity` shows the authenticated identity ID and grants. Use the intended worker's identity ID in `reserve_assignment`. For each client, choose one transport.

- **Stdio** — Configure the MCP client to run `python -m src.mcp.scoped stdio --api-url http://127.0.0.1:6969` from the checkout. Use the checkout's interpreter and have the host inject that client's `HEADLESS_PM_V2_CREDENTIAL` into the subprocess environment.
- **Streamable HTTP** — Run `python -m src.mcp.scoped streamable-http --api-url http://127.0.0.1:6969 --port 6970`. Connect the client to `http://127.0.0.1:6970/mcp/`. Configure its secret provider to send its own v2 credential in the `X-API-Key` header for every request. This launcher listens on loopback.

Each role discovers its tools with `tools/list`. The PM saves and releases a plan. The orchestrator uses `register_inventory`, `reserve_assignment`, `report_dispatch` and the recovery tools. Reservation returns dispatch metadata or an immediate `status: idle` response. A rejected call is an MCP tool error. A reservation carries an assignment ID for the worker. Use this prompt with the returned ID.

> Connect to Headless PM through MCP. Call get_assignment with assignment ID `<assignment ID>`. Follow its instructions and repository rules. Record progress, then submit your result or report a blocker. End this run.

The assigned worker calls `get_assignment` once and uses `get_context` for later reads. Keep the same MCP process through checkpoints and handoff. The adapter holds claim credentials in memory, scoped to the credential that claimed the assignment. If it restarts, the orchestrator can recover the expired lease and redispatch from the durable checkpoint. The PM and reviewer can retrieve prior proof references through their scoped tools.

The [one-click installer](#connect-codex-and-claude-code-in-one-step) and `setup/mcp_stdio.py` continue to provide the shared v1 connection. For a live v2 cutover, the host must demonstrate independent credential injection for fresh child sessions. Keep secrets in the host's credential mechanism. See the [transport inventory](docs/development/V1_BASELINE.md#scoped-v2-transport-support) for supported entry points.

## How v2 will handle the same task

The [scoped MCP connection](#connect-to-scoped-v2-mcp-manually) exposes the v2 operations for isolated testing. For this repository's current v1 board, use the [core build guide](docs/development/CORE_BUILD.md). The [first rehearsal](docs/development/FIRST_ORCHESTRATION.md) shows how to limit a run to one implementation.

1. **Plan.** The PM releases “Cancel a pending invitation.” A pending invitation can be cancelled. An accepted one must stay accepted. The PM requests a link to test results for both cases and sets the model requirements.
2. **Dispatch and implement.** The orchestrator registers available models and reserves an eligible assignment. It launches a child with the assignment ID. The developer claims it through MCP, saves a checkpoint and submits patch A with its base revision and proof link.
3. **Reject.** QA retrieves patch A in a fresh workspace, accepts an invitation, then cancels it successfully. QA records the steps and the unexpected result against A.
4. **Correct.** A fresh developer run receives the finding, adds a regression test and submits patch B. A verdict on A cannot apply to B.
5. **Verify.** A reviewer who contributed to neither patch checks both criteria against B. The server keeps both submissions, their execution histories, ratings and verdicts. Passing QA grants no permission to commit, merge or deploy.

An illustrative rework assignment might look like this.

```json
{
  "task": 1, "responsibility": "developer", "run_id": "run-42",
  "instructions": "developer@3", "context": "membership/invitations",
  "criteria": ["Cancel pending invitations", "Preserve accepted invitations"],
  "references": ["Membership guide → Invitation states"],
  "proof_request": "Link to test results for both cases.",
  "artifact": "patch-A", "feedback": "Accepted invitations can still be cancelled",
  "actions": ["get_context", "report_progress", "report_blocker", "complete_assignment"],
  "expires_at": "2027-01-15T10:30:00Z"
}
```

An empty queue returns immediately and the session ends.

```json
{"status": "idle", "reason": "no_eligible_stage"}
```

Headless PM will store versioned instructions, decisions, checkpoints, review findings and evidence. Repository rules still apply. Code lives in the repository or an approved patch store, with an immutable reference on the submission. If a replacement cannot retrieve the work, it reports a blocker for the PM.

### Pilot checklist · planned, unverified

1. **Isolate the server.** Start a dedicated instance with copied data and a separate workspace. The current installer connects to v1. Use the [manual scoped connection](#connect-to-scoped-v2-mcp-manually) to exercise provisioned credentials and expired-claim recovery in the isolated project.
2. **Separate roles.** Provision distinct PM, orchestrator, developer and QA identities with minimum grants. Test denied cross-role calls.
3. **Run one session.** Try native child delegation in Codex and Claude Code separately. Verify available models, reasoning settings and actual launch outcomes. Check that the PM can change requirements only through the board.
4. **Recover.** Test an interruption, a duplicate start, missing proof and an unavailable reviewer. Resume from the board in a fresh session. Verify that idle starts launch no children.
5. **Measure outcomes.** Compare first-pass results, rework and measured usage across every contribution. Keep human satisfaction separate from QA ratings. MCP tool traffic alone cannot measure total token usage.
6. **Pause safely.** Stop dispatch and account for active claims before changing writers. Stop on duplicate ownership, lost work, inaccessible patches or bypassed approvals.

## Provision a v2 identity locally

This separate operator test exercises the v2 identity API. The current MCP installer still uses the shared v1 key.

Point the CLI and the server at the same isolated development database. Run
`python -m src.cli.main init` to create the additive identity tables. Issue a
credential from a local operator terminal.

```bash
python -m src.cli.main issue-credential developer-01 --responsibility developer
```

The command writes the credential ID to stderr and displays the credential
once on stdout. Store the credential securely and send it as the `X-API-Key`
header to `GET /api/v2/identity` to verify its identity and grants. Use HTTPS
outside loopback. Grant PM, developer and QA responsibilities explicitly with repeatable
`--responsibility` options. New grants apply to every active credential for
that identity. Issuing another credential with no new grants retains the
identity's existing grants. Use the exact identity name when rotating a
credential. Add `--legacy-agent-id` on first issuance to keep a
reference to an existing v1 agent ID. The reference leaves v1 agent records
intact. The v2 API reads authority from the provisioned grants.

To rotate a credential, issue another for the same identity and revoke the old
credential with `python -m src.cli.main revoke-credential CREDENTIAL_ID`. v1
clients continue to use their existing shared keys. The v2 identity endpoint is
available for testing ahead of v2 task operations.

## Register an orchestrator session

On the isolated v2 database, run `python -m src.cli.main init` to create the
orchestrator grant and session tables. Provision a dedicated identity from the
local operator terminal.

```bash
python -m src.cli.main issue-credential orchestrator-01 --responsibility orchestrator
```

The orchestrator grant is exclusive. Provision PM, developer and QA grants
on other identities. Existing grants are checked whenever an operator issues
or rotates a credential. Verify the grant with `GET /api/v2/identity`.

Send the orchestrator credential in the `X-API-Key` header and use
`PUT /api/v2/orchestrator/sessions/<session-id>` with a JSON inventory. Choose a
distinct session ID for each run, using up to 128 letters, digits, periods,
underscores or hyphens. Replace the sample host, provider, model and capability
with values the operator has verified for the current host. Report currently
available concurrency, including zero when all slots are occupied.

```json
{
  "host": "Codex on development workstation",
  "provider": "OpenAI",
  "available_concurrency": 1,
  "models": [
    {
      "model_id": "replace-with-launchable-model-id",
      "capability": "advanced",
      "reasoning_efforts": ["medium", "high"]
    }
  ]
}
```

Announce every launchable model once and use an empty efforts list for any
model without reasoning effort settings. The response includes the session ID
and server-generated UTC refresh and expiry timestamps. Repeat the PUT with
the same session ID to refresh its inventory. The update replaces the full
snapshot and renews its five-minute lifetime. Use
`GET /api/v2/orchestrator/sessions` with the same credential to read the
identity's active session inventories. An expired session stops appearing
until it is refreshed. Credential rotation retains ownership of the session.

The current MCP installer uses the v1 board. Use the v2 REST API to
[reserve an assignment](#reserve-and-claim-a-v2-assignment).

## Configure v2 task context locally

On the isolated database, run `python -m src.cli.main init` to create the
additive context tables. Publish UTF-8 Markdown instructions under a positive
version number for each responsibility you plan to use. For example, with a
development task whose ID is 5, run these commands with your own instructions
and task context files.

```bash
python -m src.cli.main publish-instructions developer 1 developer.md
python -m src.cli.main set-task-context 5 developer task-context.json
```

```json
{
  "instruction_version": 1,
  "acceptance_criteria": ["Verify that a pending task stays out of developer pickup until the PM releases it."],
  "references": ["docs/development/V1_BASELINE.md#from-backlog-to-review"]
}
```

The reference points to [the relevant workflow section](docs/development/V1_BASELINE.md#from-backlog-to-review). The context API returns the reference as text. The agent chooses when to open it.

Set `pm`, `developer` and `qa` policies separately for the stages that need
them. A policy pins the instruction version for that task and responsibility.
Publish a new version and update the policy to change its instructions.
The identity needs a grant for the requested responsibility.

Send the v2 credential in the `X-API-Key` header to
`GET /api/v2/tasks/5/context?responsibility=developer`. Eligible requests return
instructions, acceptance criteria, project context, references, allowed
actions and the stage's model requirement when enabled and configured.
Developer context is available for unlocked `created` tasks, QA context
for unlocked `dev_done` tasks, and PM context for unlocked `pending` tasks.
An ineligible or unconfigured task returns 404. This endpoint previews context
for a known task. Its only available action is `get_context`. Manage release
and blockers through the PM planning API below. A reserved task's context
is available through the assignment endpoints after the intended worker claims it.

## Plan and release a task with a v2 credential

On a disposable board, create a pending task through the existing v1 interface
and [configure its developer context](#configure-v2-task-context-locally). Send
a v2 credential with the PM grant in the `X-API-Key` header for the requests below.
Replace `5` with that pending task's ID.

| Request | JSON body | Effect |
| --- | --- | --- |
| `PUT /api/v2/tasks/5/plan` | `{"revision":0,"priority":75,"prerequisites":[],"proof_request":"Show the JSON response for the agreed fixture."}` | Bring an unlocked pending task under v2 planning. Priority runs from 0 to 100. |
| `GET /api/v2/tasks/5/plan` | | Read the priority, prerequisites, blocker, proof request and current revision. |
| `POST /api/v2/tasks/5/actions/release` | `{"revision":1,"notes":"Scope and verification criteria confirmed"}` | Release a ready task. |
| `POST /api/v2/tasks/5/actions/block` | `{"revision":2,"notes":"Waiting for a product decision"}` | Block an unclaimed pending or released task and preserve its stage. |
| `POST /api/v2/tasks/5/actions/unblock` | `{"revision":3,"notes":"Product decision recorded"}` | Lift the blocker and restore eligibility at the preserved stage. |

Use the revision returned by the latest request for each subsequent write.
Release requires a title, description, branch, developer acceptance criteria
and verified prerequisites. With `PROOFS_ENABLED` on, the PM must also supply
a nonblank proof request. Prerequisites can be other v2 plans or verified
legacy tasks. A release exposes eligible developer context and lets the REST
orchestrator reserve the stage for a specific worker. Dispatch checks eligible
stages in descending priority. Development submissions and QA verdicts advance
the managed task through review and correction.

Startup adds the plan and prerequisite tables to an existing schema. Existing
tasks continue through v1 until a PM brings them into v2 planning. The v1 REST
API rejects task writes affecting a managed task or its protected prerequisites,
including hierarchy deletion. The current dashboard, Python client and legacy MCP
receive that same rejection. A PM can remove a prerequisite while the dependent
task is pending. Legacy pickup skips managed tasks and the board can still
display them. Run all writers against the updated server. Keep a database backup
before onboarding tasks and follow the migration and rollback guidance below
when returning to an older server.

## Match models for a released stage

The PM can include a `model_requirements` object when saving the plan of a
pending task. Each configured stage requires a minimum capability and a
reasoning effort. This example creates a plan with separate requirements for
development and QA.

```json
{
  "revision": 0,
  "priority": 75,
  "model_requirements": {
    "developer": {"minimum_capability": "advanced", "reasoning_effort": "high"},
    "qa": {"minimum_capability": "standard", "reasoning_effort": "medium"}
  }
}
```

Omit `model_requirements` to keep the current requirements when updating a plan.
Use an empty object to clear them while the task is pending. Operators map each
launchable model to a capability in the session inventory. `advanced` meets
both tiers. `standard` meets the standard tier. Reasoning effort must appear
exactly in that model's advertised list.

With the orchestrator credential, use
`GET /api/v2/orchestrator/sessions/<session-id>/tasks/5/models?responsibility=developer`
to check an unlocked, ready stage using that identity's own session inventory.
A compatible response lists the available model IDs and supported efforts.
A `no_match` response gives the reason when the session is missing or stale,
it has no available slots or models, or none meets the requirement. Report
that reason and the requested capability and reasoning to the PM. This check
is read-only. Actual execution attribution belongs to the contribution record.

`MODEL_CAPABILITY_ENABLED` defaults to `true`. With it set to `false`,
the same check returns all models from an active session with available slots.
The PM plan retains its requirements. Credentials and stage eligibility apply
in both modes.

When upgrading an experimental v2 installation, remove `required_skills`
from context JSON and use the PM plan to configure model requirements.
Existing skills, roles and levels remain available in stored history.

## Request proof before release

`PROOFS_ENABLED` defaults to `true`, independently of
`MODEL_CAPABILITY_ENABLED`. With proofs enabled, the release endpoint returns
409 until the PM saves a nonblank `proof_request` in the pending plan. With
proofs disabled, the PM can release a plan without a request.

Write the request as plain text describing what the reviewer and human need to
verify. The PM plan and eligible developer and QA context return the text as
saved, including requests supplied when proofs are disabled. Omit the field
in a plan update to retain it, or send `null` to clear it while the task is
pending. Existing plans retain their status on upgrade. The requirement applies
when the PM uses the v2 release action. Proof delivery and review are later
milestones.

## Reserve and claim a v2 assignment

On the isolated v2 database, run `python -m src.cli.main init` to create the
assignment tables. Provision distinct credentials for the orchestrator and
workers. With the intended worker's credential, `GET /api/v2/identity` returns
the numeric `identity_id` needed for the reservation request.

With the orchestrator's credential, send
`POST /api/v2/orchestrator/sessions/<session-id>/assignments` to an active session.

```json
{"run_id":"dispatch-001","worker_identity_id":3}
```

Higher priority runs first, with task ID breaking ties. The server checks stage
and dependency status, grants, worker workload, QA independence and enabled
model requirements. QA eligibility requires recorded contributor history.
Use optional `model_id` and `reasoning_effort` fields to narrow the advertised
model choice. Omitting them selects the first compatible advertised model and
uses the stage's required effort when configured. Each worker can hold one
assignment and each session can hold up to its advertised concurrency.

The response contains the assignment ID, responsibility, model selection,
applicable requirements and expiry, or an immediate `idle` response with a
reason. Reusing the run ID under the same orchestrator identity returns its
original outcome, including idle. Use a fresh run ID for a new decision.

Pass the assignment ID to the intended worker. The worker sends its own
credential to `POST /api/v2/assignments/<assignment-id>/claim`, then can reread
its scoped context with `GET /api/v2/assignments/<assignment-id>/context`.
Claim within five minutes of reservation. Claim starts a five-minute lease and
returns an `X-Assignment-Token` response header. Keep the token in the worker
session with its credential when using REST directly. The scoped MCP adapter holds
this token inside the MCP process and returns the assignment context to the worker.

## Checkpoint and recover a v2 assignment

Send the worker's credential and `X-Assignment-Token` to
`POST /api/v2/assignments/<assignment-id>/actions/progress`. Use a unique
request ID and describe the saved work in the request body.

```json
{"request_id":"checkpoint-1","notes":"API change saved and ready for tests","artifact":"/private/project/work/attempt-1.patch"}
```

The artifact reference is optional. Use a file or link the project can retrieve
after a worker session ends. Each new checkpoint renews the lease. Repeating the
same request with its ID while the lease is active returns the saved receipt and
expiry. Use a new request ID for each checkpoint. The server rejects stale tokens
after expiration and reassignment, including tokens from the current worker's
earlier assignments. A new claim includes the latest checkpoint for that stage
and identifies the assignment and run that saved its notes. A notes-only
checkpoint retains the most recent artifact for the stage, including across
attempts. The `artifact_source` identifies the assignment, run and timestamp
that saved the reference.

Use the same body at `POST /api/v2/assignments/<assignment-id>/actions/blocker`
to record a blocker and give up the claim. The task retains its stage. The PM can
read the blocker in the plan and resolve it with the current plan revision.

After a restart, register or refresh the orchestrator session. Read
`GET /api/v2/orchestrator/sessions/<session-id>/recovery` and compare the
assignment states with the host's child sessions. The recovery list exposes
dispatch metadata and indicates whether a checkpoint or artifact exists. A
session returning `idle` with `recovery_required` needs reconciliation before
a new dispatch. Use a fresh run ID after recovery. Existing assignments claimed
before leases were introduced can be reconciled after their original expiry.

| Observed state | Body for `POST /api/v2/orchestrator/sessions/<session-id>/recovery/<assignment-id>` |
| --- | --- |
| Live reservation or claim from the same orchestrator identity | Send `{"state":"reserved"}` or `{"state":"claimed"}` after reconciling with the host. A live assignment continues to occupy a slot in the resumed session. Wait for its expiry if the child is missing. |
| Expired launch or child without a saved artifact reference | Send `{"state":"lost_launch"}` or `{"state":"lost_child"}`. The stage becomes eligible again. The dispatch and saved checkpoints stay in history. |
| Expired launch or child with a saved artifact reference | Include `"artifact_access":"available"` or `"artifact_access":"missing"` using the host's or PM's access check, including after a notes-only renewal. The hold stays in place until the check is reported. A missing artifact releases the hold and blocks the stage for PM review. |

The PM can read checkpoint notes and the artifact reference at
`GET /api/v2/tasks/<task-id>/recovery?responsibility=developer` or use
`responsibility=qa` for review. After the PM resolves the blocker and unblocks
the task, the next worker can recover the notes with the missing reference flagged.

### Report and read execution history

The v2 API records plan revisions, dispatch outcomes and the worker attempts
attached to each reservation. An expired launch or worker keeps its own attempt
with its interruption state. A later reservation has a fresh run ID. Developer
attempt numbers continue across corrections. QA has its own sequence.

| Reporter | Request |
| --- | --- |
| PM | Include an optional `execution` object in the existing plan or planning action request. It accepts a `run_id`, a `task_part` and observed model and measurement fields. Otherwise the server names the planning run from the task ID and revision. |
| Orchestrator | Send `POST /api/v2/orchestrator/sessions/<session-id>/runs/<run-id>/execution` under the identity and original session that reserved the run. Report the launch observation. A restarted client using the same identity can use that original URL. |
| Assigned worker | Send `POST /api/v2/assignments/<assignment-id>/execution` with the worker credential and the current `X-Assignment-Token`. Include the contribution and, when available, the task part, submission reference and proof reference. |

Use a stable `request_id` for each report phase, `started` or `finished`.
An identical retry returns the saved report. An attempt can have one report per
phase. Finished reports require an outcome of `completed`, `failed` or
`interrupted`. Worker reports require a live claim and leave its expiry
unchanged. For example, a worker can send this body to report a contribution.

```json
{
  "request_id": "work-finished",
  "phase": "finished",
  "outcome": "completed",
  "observed_provider": "runtime-provider",
  "observed_model": "runtime-model",
  "task_part": "negative rounding",
  "contribution": "Added the negative rounding case",
  "submission_ref": "revision-b",
  "proof_ref": "/private/project/rounding-test.txt"
}
```

Send `observed_effort` when the runtime reports it. Include `usage` with
`input_tokens` and `output_tokens`, or `cost` with `amount_microunits` and a
three-letter `currency`, only for measured quantities. Omitted values remain
null, including when a model was selected for launch but its runtime identity
was unavailable.

The PM reads the full managed task history at
`GET /api/v2/tasks/<task-id>/executions`. It includes the server's assignment
state, each reporter's observations, the PM's model requirement and the
orchestrator's launch selection. A finished execution report records the
reporter's outcome and references. Submission acceptance and review verdicts
require separate actions. Pre-existing assignments can record execution data on
their next claim, report or reconciliation. Earlier observations remain unknown.

### Submit and review a specific change

The assigned developer sends `POST /api/v2/assignments/<assignment-id>/complete`
with their credential and current `X-Assignment-Token`. The body includes
`request_id`, `contribution`, `base`, an exact `revision` or retrievable
`patch_ref`, and the `test_results` and `gaps` lists. It also includes a
`proof_ref` file or link when the claimed context shows `proof_required`.
Keep referenced patches
and proof in private project storage that QA and the human can open. Use a
separate retained artifact for each changed patch or proof.

A completed submission moves the task to `dev_done` and releases the hold.
The next claimed QA assignment receives the submission and its existing
history in context. The reviewer sends
`POST /api/v2/assignments/<assignment-id>/review` with their credential and
current assignment token. Include `request_id`, the `submission_id` from the
submission's `execution_id`, an `approved` or `rejected` verdict, `findings`,
a `developer_rating` from 1 to 5 and an optional `rating_comment`.

When a submission includes proof, QA checks that both the reviewer and the
human can retrieve it and records `proof_access` as `verified` or
`inaccessible`. Inaccessible proof requires rejection. Omit `proof_access`
when the submission has no proof. Approval moves the task to `qa_done`.
Rejection returns it to `created` for another developer assignment with the
prior findings available in context. Earlier developers remain ineligible to
review the task. Each correction has its own submission and needs a fresh verdict.

An identical retry with the original assignment credential and token returns the
stored handoff. A different request or an expired assignment without a stored
handoff cannot advance the task. The PM-facing
`GET /api/v2/tasks/<task-id>/submissions` returns the retained submissions, proof
references and attributed QA verdicts and ratings. The execution history
provides the rest of the contribution history. QA ratings evaluate the specific
developer submission. Human satisfaction is optional and separate.

## Reopen this repository’s development board

For this repository's local v2 board, the database is `headless-pm-v2.db` in the checkout. To reopen that board after stopping the API, run the following from the same checkout with its environment activated. This leaves any other database configured in `.env` untouched. Start the dashboard separately as in [step 2](#2-open-the-dashboard).

```bash
DB_CONNECTION=sqlite DATABASE_URL="sqlite:///$PWD/headless-pm-v2.db" \
  PROJECT_NAME="Headless PM v2" PROJECT_DOCS_PATH="$PWD/docs" \
  INSTRUCTIONS_PATH="$PWD/AGENTS.md" SHARED_PATH="$PWD" \
  ENVIRONMENT=production DASHBOARD_PORT="" \
  python -m uvicorn src.main:app --host 127.0.0.1 --port 6969
```

## Moving an existing project

**Stay on v1 during development.** Keep your queue, role files and workers running. Inventory scripts, schedules, active locks and workspaces. Back up the database and configuration and test a restore separately.

| At an approved cutover | What to do |
| --- | --- |
| Project history | Preserve IDs, hierarchy, comments, documents, mentions, evaluations and changelog. Reconcile counts and owners. |
| Roles and work in progress | Preserve historical roles and levels. Review developer grants and model requirements separately. Review architect and privileged grants manually. Keep pending work gated, `created` ready and `dev_done` awaiting QA. Inspect `under_work` with its owners. Preserve historical milestones without inferring review evidence. |
| Writers | Pause old loops, tmux workers and scripts, drain locks and reconcile artifacts before enabling orchestrator dispatch. Retire copied prompts and adapters only after their consumers migrate. |

**Rollback** — Freeze writes and stop dispatch. Export v2 history and artifacts, reconcile all new work against a separate restored v1 backup, then verify counts, owners and evidence before resuming the v1 application and workers. Leave unresolved tasks paused.

## Run v1 locally

This reference covers the Python client on [`main`](https://github.com/madviking/headless-pm/tree/main). See also the [original v1 quick start](https://github.com/madviking/headless-pm/blob/191061a615cec89f122efa738f4d9684b0e924e6/README.md#-quick-start). For `v2`, [connect through MCP](#connect-codex-and-claude-code-in-one-step).

Use a fresh directory, Python 3.11+ and a trusted local machine. This example uses a disposable SQLite database. Keep existing installations on their current configuration. The v1 API accepts shared keys and the dashboard exposes its configured key to the browser.

### 1. Start the API

```bash
git clone --branch main https://github.com/madviking/headless-pm.git
cd headless-pm
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r setup/requirements.txt
cp -n env-example .env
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

### Where MCP support ends on main

Use the Python client for the v1 walkthrough. This table describes the [original MCP implementations](https://github.com/madviking/headless-pm/tree/191061a615cec89f122efa738f4d9684b0e924e6/src/mcp) on `main`. The [MCP installer](#connect-codex-and-claude-code-in-one-step) uses the updated stdio server on `v2`.

| Entry point | Current limitation |
| --- | --- |
| `start.sh` → `simple_sse_server.py` | Lists `get_next_task` but only handles registration and context. |
| `python -m src.mcp` → `server.py` | Task creation omits required fields. Lock and status put the agent ID in the body while REST expects a query parameter. The packaged `headless-pm-mcp` script points directly to an async function. |
| `http_server.py` and `streamable_http_server.py` | Send `skill_level` instead of `level` for pickup. A failed request can look like an empty queue. |
| `sse_server.py` | Advertises task operations its call handler does not implement. Both SSE variants send an unsupported `mcp_sse` connection type. |
| `stdio_bridge.py` | Needs the HTTP adapter's `/mcp/tools` routes. The simple SSE service lacks them. |
| `websocket_server.py` | Calls tool handlers that the base class defines as local functions, leaving dispatch incomplete. |
| [Standalone Claude bridge](agents/claude/headless-pm-mcp-bridge.py) | Uses a fixed `mcp-agent` identity for lock and status and can report success on failed writes. |

See the [transition plan](docs/development/V2_TRANSITION_PLAN.md) for phase checks, pilot decisions and release approval. [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
