# Headless PM dashboard

The dashboard supports an explicit v1 connection or a v2 connection scoped to the signed-in operator. Run it from this directory after installing the Node dependencies.

## v2 local setup

Use the matching v2 API on a trusted local project. Provision the operator through the existing credential CLI from the repository root, against that project's database:

```bash
python -m src.cli.main issue-credential dashboard-pm --responsibility pm
```

Keep the issued credential private and enter it in the dashboard. Use an identity with one responsibility. The API decides whether that identity can read a task plan.

```bash
cd dashboard
npm install
DASHBOARD_MODE=v2 DASHBOARD_ORIGIN=http://127.0.0.1:3001 \
  DASHBOARD_V2_API_URL=http://127.0.0.1:6969 npm run dev -- --hostname 127.0.0.1
```

Open [the dashboard](http://127.0.0.1:3001), sign in, and enter a task ID for an existing v2 plan. Sign out before signing in with another identity.

The dashboard server holds the operator credential in process memory for an opaque, 30-minute browser session. Its cookie is HttpOnly and SameSite Strict. The server requires HTTPS except on loopback and uses Secure cookies for HTTPS. The configured dashboard origin is the trusted origin for session changes. Keep the dashboard and API logs free of sensitive request headers, cookies and sign-in bodies. Use a single dashboard process for this local setup. Restarting it signs out every operator.

The dashboard makes fixed v2 requests to the configured API. Each request uses the operator's credential and the API's current grants. Scoped responses use private, no-store caching, and signing out clears displayed plans across dashboard tabs. A dashboard session can expire even if the underlying credential remains valid. Revoke a v2 credential through the existing CLI when its API access should end.

## v2 task actions

Open a task plan as a PM to see the actions the API allows at the current revision. Enter notes before releasing, blocking or unblocking. Use **Refresh plan** after a conflict or connection failure, then review the updated status and actions before retrying. Unsent action notes are encrypted in that tab’s storage and can be reopened while the same PM dashboard sign-in is active. Saving the action or choosing **Clear draft** removes them. Signing out, changing sessions or losing PM access discards them.

Open task history to inspect existing proof and locate a stalled assignment or rejected submission. Use the assignment ID with the orchestrator's scoped MCP recovery tools. The orchestrator checks saved artifacts before arranging a replacement. Assigned developers and independent reviewers submit their work through their scoped sessions.

The dashboard checks the request origin and session before forwarding a planning action to its fixed API endpoint. The API checks the current plan revision, stage, ownership and prerequisites again when applying the change.

## v2 agent activity read

`GET /api/scoped/agent-activity` uses the operator's dashboard session. It calls `GET /api/v2/dashboard/agent-activity` with that operator's credential. A dedicated PM can read project-wide operational fields. A dedicated orchestrator can see only sessions and assignments owned by that identity. The private orchestrator inventory route remains owner-scoped.

The response includes a UTC observation time, counts across the viewer's scope, current session inventory, open holds and recent released attempts. Each list has a default limit of 25 and accepts `limit` from 1 to 100. Session rows cap the advertised list at 25 models and 16 reasoning efforts per model and mark truncation. Attempt rows are ordered by newest recorded execution ID, with assignment ID as a tie breaker.

Inventory expires five minutes after refresh. A claim counts as active while its hold and lease are current. Expired holds remain visible until reconciliation, and released attempts retain their execution, submission and review IDs. The slot count subtracts outstanding originating or adopted holds from the advertised capacity. Dispatch still checks recovery, model compatibility and eligibility. Capacity is unknown when no in-scope inventory is current. Missing ownership signals yield an unknown state.

## System Health

Open **System Health** at `/health` with a scoped PM identity. The page shows workflow readiness, service observations and stalled assignments from a read-only snapshot. Each workflow issue names the role that can act and links to the affected task. Use **Refresh health** after recovery to verify clearance. Timestamps are in UTC. The dashboard requires observations less than five minutes old to confirm current availability, and retains dated information after a refresh failure while access is still valid. The v1 page shows recorded service observations.

## v1-only installation

Set `DASHBOARD_MODE=v1` and set `NEXT_PUBLIC_API_URL` to the v1 API's origin. Open the dashboard and enter your v1 API key. The key stays in the current tab's memory and is sent directly to that API using the legacy contract. Reloading the tab requires the key again. Remove the old `NEXT_PUBLIC_API_KEY` from local configuration before starting the dashboard. Use a trusted API origin and a private connection.

### Automatic reads on a private local installation

Export the existing private v1 API key into the dashboard process environment. The dashboard picks the first nonempty value from `API_KEY_HEADLESS_PM`, `API_KEY` and `HEADLESS_PM_API_KEY`. An installation that already exports one of these variables can reuse it directly.

```bash
cd dashboard
DASHBOARD_MODE=v1 DASHBOARD_V1_AUTO_READ=1 DASHBOARD_ORIGIN=http://127.0.0.1:3001 \
  DASHBOARD_V1_API_URL=http://127.0.0.1:6969 NEXT_PUBLIC_API_URL=http://127.0.0.1:6969 \
  npm run dev -- --hostname 127.0.0.1
```

Bind the API and dashboard to loopback and open the exact configured dashboard origin, such as [Tasks](http://127.0.0.1:3001/tasks). Both private origins must use literal `127.0.0.1` or `[::1]` addresses. Use this mode on a trusted local machine with no forwarding or public reverse proxy. Tasks, Agents, Communications and other legacy reads load on each visit through the dashboard server. The configured key stays in the server process. To make changes, open **Local read access. Enter a key to edit.** and connect with your v1 key for the current tab.

## Disposable verification and fixture

From the repository root, use the Python environment for your platform and a local Playwright Chromium installation. Set `DASHBOARD_CHROMIUM_PATH` to an installed Chromium executable to use that binary.

```bash
python -m tests.check_dashboard_scope /path/to/a/new/private/evidence-directory
```

The check uses separate SQLite fixtures and loopback ports for the v1-only and v2 installations. It writes redacted cases and browser screenshots. The v2 fixture seeds separate scoped identities, a legacy task, a reviewed v2 task, orchestrator inventory, two developer submissions, two independent verdicts and proof files through the real API. Later dashboard work can use `python -m tests.dashboard_fixture /path/to/a/new/disposable-project` as a child process. Its first stdout line is a **private** JSON bootstrap with the loopback API URL, task ID and generated keys. Read that line through a pipe and keep it out of logs, prompts and evidence. Pass `--legacy` to serve a separate v1-only API. Stop the fixture process after use.

Run `python -m tests.check_dashboard_local_reads /path/to/a/new/private/evidence-directory` to check automatic v1 reads, manual v1 sign-in and scoped v2 sign-in on disposable installations.

### Scoped task history and proof

Enter a task ID and choose **View task history**. The scoped task detail uses the PM grant, like the existing v2 execution and submission history. Agents, Analytics and Health can link to the same task detail using `taskDetailHref` from `src/scoped/task-links.ts`. Pass the current view query as `source` to retain its filters and pass the execution or submission ID to focus the relevant record.

To enable local file proof, set `DASHBOARD_PROOF_ROOT` to the absolute path of a dedicated proof-only directory in the **API process** environment. Keep application configuration, credentials and database files outside this directory. A recorded proof may use a path relative to that directory or an absolute path within it. Regular files up to 10 MiB can be opened by a signed-in PM. Plain UTF-8 opens in the browser and binary files download. Symlinks within the proof directory are unsupported. HTTP(S) proof links open directly under the browser's own access permissions, and the dashboard reports the recorded review's proof-access result separately.
