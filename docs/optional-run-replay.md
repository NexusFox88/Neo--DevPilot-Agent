# Reopen a coding run after the phone disconnects

Use this optional backend route on a **single-owner** installation. It runs the existing ReAct or Claude Code handler in a background task and keeps an ordered progress timeline in a local Hexagon workspace. All holders of the Admin key share that workspace. The default routes and phone UI are unchanged.

## Set up the backend

Start a [local Hexagon control plane](https://docs.hexagon.autos/en/start/local) on the backend host. Install the pinned wheel alongside the normal backend dependencies with `python -m pip install -r requirements-hexagon.txt`. Set the following in the backend service environment.

- Keep `JARVIS_API_KEY` configured. These routes require the Admin key even in development.
- Point `HEXAGON_DATA_DIR` at the local control plane's private data directory.
- Generate `HEXAGON_BINDING_KEY` once with `python -c "import secrets; print(secrets.token_hex(32))"`. Keep it in the backend secret store.
- Set `HEXAGON_INSTANCE_ID` to a fresh UUID for this installation. Keep both stable across restarts. Run one backend process. The native startup sweep can mark work owned by another process as failed.

Restart the backend. Leave `HEXAGON_INSTANCE_ID` unset to disable the routes and skip the SDK import. Only the backend needs the SDK.

## Already opened a ReAct run?

Reuse the ID returned by `POST /api/v1/runs`. Send it as both `run_id` in the ReAct body and the UUID at the end of the optional route. Pass the original device ID as `pairing_code` and its workspace as `workspace_root`. Submit through one route only. The native stream still claims the run and owns its events, approvals and receipts. The optional worker consumes that stream after the phone disconnects.

Keep the two cursors separate. Use the native ID with `GET /api/v1/runs/{id}?after_seq=…` for step details. The optional route returns a different handle for its progress stream. An admin checking an interrupted edit must still verify the laptop receipt. A completed progress stream cannot prove an edit landed.

## Submit once and reconnect

Use the existing authenticated HTTP client with the `X-API-Key` header. All paths below are relative to `/api/v1/mobile/project/hexagon`.

1. If you have no native run, save a fresh UUID with the task before submitting. POST the usual agent-stream body to `/react/{uuid}` or the claude-code-stream body to `/claude/{uuid}`. A 202 returns `{"run":"…"}`. Save that run ID. A lost acknowledgment can be reconciled with the identical request and UUID. Changed input or mode returns 409.
2. GET `/{run}/stream`. Each SSE frame carries an `id` and a JSON object with `id` and `type`. Commit the saved cursor and the corresponding view together. Reconnect with `Last-Event-ID` set to the last committed ID. A 204 means the finished run has no more events.
3. For JSON, GET `/{run}/events?after=0`. Fetch subsequent pages using the last saved ID. Stop on `run.completed`, `run.failed` or `run.cancelled`. An empty page alone does not prove completion.

The phone sees event types, not prompts, tokens, file contents or tool results. A disconnect leaves the task running in the backend process.

## The laptop died during an edit

Read `GET /{run}/recovery` under the same route prefix. A final `agent.tool_call` means the tool started. It tells you nothing about whether the file changed. Keep the original job ID. A new one could apply the edit twice.

For a single-owner backend, an admin can close an interrupted run after checking **both** records below.

- Confirm the original worker and any child writers have stopped on every host. Save the supervisor record under a UUID.
- Check the exact operation at that checkpoint against a durable workspace receipt. Save the verified result under a different UUID. A missing receipt or a timeout leaves the outcome unknown. In that case leave the run open.

Send `POST /{run}/reconcile` with the original `after` string, `stop_id`, `receipt_id` and `outcome` (`applied` or `not_applied`). Keep the records private. The endpoint trusts the admin to verify them. It checks the local task list and the checkpoint, but cannot tell whether a worker on another host is alive. If the response is lost, resend the identical body. On 409 read the timeline again and investigate.

The workflow ends as `failed` because the agent was interrupted. The recovery view reports the edit separately. No command runs and no edit is undone. This endpoint cannot cancel a worker.
