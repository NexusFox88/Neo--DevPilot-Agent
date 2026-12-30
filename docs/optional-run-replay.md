# Reopen a coding run after the phone disconnects

Use this optional backend route on a **single-owner** installation. It runs the existing ReAct or Claude Code handler in a background task and keeps an ordered progress timeline in a local Hexagon workspace. All holders of the Admin key share that workspace. The default routes and phone UI are unchanged.

## Set up the backend

Start a [local Hexagon control plane](https://docs.hexagon.autos/en/start/local) on the backend host. Install the pinned wheel alongside the normal backend dependencies with `python -m pip install -r requirements-hexagon.txt`. Set the following in the backend service environment.

- Keep `JARVIS_API_KEY` configured. These routes require the Admin key even in development.
- Point `HEXAGON_DATA_DIR` at the local control plane's private data directory.
- Generate `HEXAGON_BINDING_KEY` once with `python -c "import secrets; print(secrets.token_hex(32))"`. Keep it in the backend secret store.
- Set `HEXAGON_INSTANCE_ID` to a fresh UUID for this installation. Keep both the UUID and the binding key stable across workers and restarts.

Restart the backend. Leave `HEXAGON_INSTANCE_ID` unset to disable the routes and skip the SDK import. Only the backend needs the SDK.

## Submit once and reconnect

Use the existing authenticated HTTP client with the `X-API-Key` header. All paths below are relative to `/api/v1/mobile/project/hexagon`.

1. Save a fresh UUID with the task before submitting. POST the usual agent-stream body to `/react/{uuid}` or the claude-code-stream body to `/claude/{uuid}`. A 202 returns `{"run":"…"}`. Save that run ID. A lost acknowledgment can be reconciled with the identical request and UUID. Changed input or mode returns 409.
2. GET `/{run}/stream`. Each SSE frame carries an `id` and a JSON object with `id` and `type`. Commit the saved cursor and the corresponding view together. Reconnect with `Last-Event-ID` set to the last committed ID. A 204 means the finished run has no more events.
3. For JSON, GET `/{run}/events?after=0`. Fetch subsequent pages using the last saved ID. Stop on `run.completed`, `run.failed` or `run.cancelled`. An empty page alone does not prove completion.

The timeline holds event types only. Prompts, tokens, file contents and tool results stay out of it. The background task survives a phone disconnect but runs in the backend process. If the backend dies, a stream ends unexpectedly or a write times out, inspect the existing job and laptop workspace before acting. A claim without a confirmed finish may already have changed files. Do not resubmit under a fresh UUID to force a retry. This adapter does not implement laptop action reconciliation or confirmed cancellation.
