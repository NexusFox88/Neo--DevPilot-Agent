"""Exercise the HTTP boundary with the optional package absent."""

import asyncio
import json
import secrets
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis import hexagon_bridge as bridge
from tests.test_runs_stream import leaky_tool  # noqa: F401 - reuse the native stream fixture

BASE = "/api/v1/mobile/project/hexagon"


class HistoryError(Exception):
    code = "event_source_conflict"
    status = 409


def test_disabled_has_no_routes_or_sdk_requirement(monkeypatch):
    monkeypatch.delenv("HEXAGON_INSTANCE_ID", raising=False)
    monkeypatch.setitem(sys.modules, "hexagon", None)
    from jarvis.main import create_app

    assert not any(BASE in path for path in create_app().openapi()["paths"])


@pytest.fixture()
def history():
    app = FastAPI()
    store = Mock()
    instance = uuid4()
    job = store.track.return_value
    job.id = str(uuid4())
    job.claim.side_effect = [None, HistoryError()]
    store.external_run.return_value = {"executor": f"devpilot/{instance}", "state": "completed"}
    bridge.install(app, store, HistoryError, instance=instance, binding_key=secrets.token_bytes(32))
    with TestClient(app) as phone:
        yield phone, store


def test_no_owner_fails_closed(no_admin_key, history):
    phone, store = history
    assert phone.get(f"{BASE}/{uuid4()}/stream").status_code == 503
    assert not store.mock_calls


@pytest.mark.parametrize("mode", ["react", "claude"])
def test_detach_and_reopen(mode, history, with_admin_key, admin_key, monkeypatch):
    phone, store = history
    path = f"{BASE}/{mode}/{uuid4()}"
    payload = {"message": "private input"}
    assert phone.post(path, json=payload).status_code == 401
    assert not store.mock_calls
    phone.headers["X-API-Key"] = admin_key

    job = store.track.return_value
    started, release, complete = asyncio.Event(), asyncio.Event(), asyncio.Event()
    job.finish.side_effect = lambda state: phone.portal.call(complete.set)

    async def frames():
        started.set()
        await release.wait()
        yield 'data: {"type":"token","content":"private"}\n\n'
        yield 'data: {"type":"done","content":"private"}\n\n'
        yield "data: [DONE]\n\n"

    async def execute(request):
        return SimpleNamespace(body_iterator=frames())

    monkeypatch.setattr(
        bridge, "agent_stream" if mode == "react" else "claude_code_stream", execute
    )
    first = phone.post(path, json=payload)
    assert first.status_code == 202
    phone.portal.call(asyncio.wait_for, started.wait(), 3)
    assert phone.post(path, json=payload).json() == first.json() == {"run": job.id}
    job.finish.assert_not_called()
    phone.portal.call(release.set)
    phone.portal.call(asyncio.wait_for, complete.wait(), 3)
    job.finish.assert_called_once_with("completed")
    job.emit.assert_called_once_with("frame/0", "agent.done")
    assert "private" not in str(store.track.call_args)


def test_replay_is_scoped_and_exclusive(history, with_admin_key, admin_key):
    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    run = str(uuid4())
    path = f"{BASE}/{run}"
    store.external_events.return_value = {
        "events": [{"id": "4", "type": "run.completed", "data": {"private": True}}]
    }
    reply = phone.get(path + "/stream", headers={"Last-Event-ID": "3"})
    store.external_events.assert_called_once_with(run, after="3")
    assert reply.text.startswith("id: 4\ndata: ")
    assert json.loads(reply.text.split("data: ")[1]) == {"id": "4", "type": "run.completed"}
    store.external_events.return_value = {"events": []}
    assert phone.get(path + "/stream", headers={"Last-Event-ID": "4"}).status_code == 204
    assert phone.get(path + "/stream", headers={"Last-Event-ID": "-1"}).status_code == 422
    store.external_run.return_value["executor"] = "another-installation"
    store.external_events.reset_mock()
    for suffix in ("/events", "/stream"):
        assert phone.get(path + suffix).status_code == 404
    store.external_events.assert_not_called()


def test_relaunch_with_a_cursor_ahead_of_the_saved_timeline(history, with_admin_key, admin_key):
    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    run = str(uuid4())
    path = f"{BASE}/{run}/events"
    retained = [{"id": str(i), "type": "agent.progress"} for i in range(1, 13)]
    retained[-1]["type"] = "run.completed"

    def page(run_id, *, after):
        assert run_id == run
        return {"events": retained[int(after) :]}

    store.external_events.side_effect = page
    # The stream delivered eight events, but only six rows made it to disk.
    saved = retained[:6]
    stale = phone.get(path, params={"after": "8"}).json()["events"]
    assert [row["id"] for row in stale] == ["9", "10", "11", "12"]
    for prefix in (saved, []):
        params = {"after": prefix[-1]["id"]} if prefix else {}
        reply = phone.get(path, params=params)
        assert reply.status_code == 200
        assert prefix + reply.json()["events"] == retained
    store.track.assert_not_called()


def test_uncertain_claim_does_not_start_or_retry(history, with_admin_key, admin_key, monkeypatch):
    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    store.track.return_value.claim.side_effect = TimeoutError("private")
    execute = Mock()
    monkeypatch.setattr(bridge, "agent_stream", execute)
    result = phone.post(f"{BASE}/react/{uuid4()}", json={"message": "hello"})
    assert result.status_code == 503 and "private" not in result.text
    store.track.return_value.claim.assert_called_once()
    execute.assert_not_called()


@pytest.mark.parametrize("kind, ended", [("error", True), ("done", False)])
def test_failed_or_truncated_stream_never_reports_success(
    history, with_admin_key, admin_key, monkeypatch, kind, ended
):
    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    job = store.track.return_value

    settled = threading.Event()
    job.finish.side_effect = lambda state: settled.set()
    monkeypatch.setattr(bridge.log, "warning", lambda message: settled.set())

    async def frames():
        yield f'data: {{"type":"{kind}"}}\n\n'
        if ended:
            yield "data: [DONE]\n\n"

    async def execute(request):
        return SimpleNamespace(body_iterator=frames())

    monkeypatch.setattr(bridge, "agent_stream", execute)
    assert phone.post(f"{BASE}/react/{uuid4()}", json={"message": "go"}).status_code == 202
    assert settled.wait(3)
    if ended:
        job.finish.assert_called_once_with("failed")
    else:
        job.finish.assert_not_called()


def test_only_matching_interrupted_run_can_be_reconciled(history, with_admin_key, admin_key):
    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    job = store.tracked.return_value
    job.id = str(uuid4())
    point = {
        "run_id": job.id,
        "after": "3",
        "state": "running",
        "last_type": "agent.tool_call",
        "resolution": None,
    }
    job.recovery.return_value = point
    path = f"{BASE}/{job.id}"
    proof = {
        "after": "3",
        "outcome": "applied",
        "stop_id": str(uuid4()),
        "receipt_id": str(uuid4()),
    }
    assert phone.get(path + "/recovery").json()["outcome"] is None
    assert phone.post(path + "/reconcile", json={**proof, "after": "2"}).status_code == 409
    assert phone.post(path + "/reconcile", json={**proof, "path": "/tmp"}).status_code == 422
    assert phone.post(path + "/reconcile", json={**proof, "outcome": "unknown"}).status_code == 422
    point["last_type"] = "agent.progress"
    assert phone.post(path + "/reconcile", json=proof).status_code == 409
    point["last_type"] = "agent.tool_call"
    job.reconcile.assert_not_called()
    reply = phone.post(path + "/reconcile", json=proof)
    assert reply.json() == {"run": job.id, "state": "failed", "outcome": "applied"}
    point.update(state="failed", resolution=proof, after="4", last_type="run.failed")
    assert phone.post(path + "/reconcile", json=proof).json() == reply.json()
    job.reconcile.assert_called_once()
    assert (
        phone.post(path + "/reconcile", json={**proof, "outcome": "not_applied"}).status_code == 409
    )
    loaded = phone.get(path + "/recovery")
    assert loaded.json()["outcome"] == "applied"
    assert proof["stop_id"] not in loaded.text and proof["receipt_id"] not in loaded.text
    store.external_run.return_value["executor"] = "another-installation"
    assert phone.get(path + "/recovery").status_code == 404
    assert phone.post(path + "/reconcile", json=proof).status_code == 404
    job.reconcile.assert_called_once()


def test_native_run_is_scoped_before_dispatch(
    history, with_admin_key, admin_key, fresh_data_dir, leaky_tool
):
    from jarvis.storage import Database, RunRepository

    phone, store = history
    phone.headers["X-API-Key"] = admin_key
    repo = RunRepository(Database(fresh_data_dir / "jarvis.db"))
    run = repo.create("AB12CD", workspace="shop", intent="check the delivery fee", agent_path="react")
    path = f"{BASE}/react/{run.id}"
    body = dict(message=run.intent, workspace_root=run.workspace, pairing_code=run.device_id, run_id=run.id)

    assert phone.post(f"{BASE}/react/{uuid4()}", json=body).status_code == 409
    assert phone.post(path, json=body | {"pairing_code": "XY98ZZ"}).status_code == 404
    assert phone.post(path, json=body | {"workspace_root": "other"}).status_code == 409
    assert not store.mock_calls

    complete = threading.Event()
    job = store.track.return_value
    job.finish.side_effect = lambda state: complete.set()
    first = phone.post(path, json=body)
    assert first.status_code == 202 and complete.wait(5)
    assert phone.post(path, json=body).json() == first.json()
    job.finish.assert_called_once_with("completed")
    assert repo.get(run.id).status == "completed"
    assert [event.type for event in repo.events(run.id)].count("tool_call") == 1
    assert run.intent not in str(job.emit.call_args_list)
    assert "README.md" not in str(job.emit.call_args_list)
