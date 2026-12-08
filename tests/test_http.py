"""Streamable HTTP sessions, request cancellation, and editor serialization."""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import asynccontextmanager
from importlib.metadata import version as package_version
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp.server import Server as MCPServer
from websockets.asyncio.client import connect

from aseprite_mcp.http import create_app


@asynccontextmanager
async def service():
    with socket.socket() as reserved, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        reserved.bind(("127.0.0.1", 0))
        http_port = listener.getsockname()[1]
        editor_port = reserved.getsockname()[1]
        reserved.close()
        app = create_app(editor_port, http_port)
        http = uvicorn.Server(uvicorn.Config(app, ws="none", log_level="warning"))
        task = asyncio.create_task(http.serve(sockets=[listener]))
        try:
            for _ in range(200):
                if http.started:
                    break
                if task.done():
                    await task
                await asyncio.sleep(0.01)
            assert http.started
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{http_port}", trust_env=False,
                headers={"Accept": "application/json, text/event-stream"},
            ) as client:
                yield client, editor_port
        finally:
            http.should_exit = True
            await asyncio.wait_for(task, 5)


async def initialize(client):
    result = await client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "1"}},
    })
    result.raise_for_status()
    headers = {"mcp-session-id": result.headers["mcp-session-id"],
               "mcp-protocol-version": result.json()["result"]["protocolVersion"]}
    response = await client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "method": "notifications/initialized",
    })
    response.raise_for_status()
    return headers


async def call(client, headers, request_id, name, **args):
    return await client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    })


@pytest.mark.asyncio
async def test_status_identifies_http_service_without_editor():
    async with service() as (client, _):
        headers = await initialize(client)
        response = await call(client, headers, 2, "get_status")
        response.raise_for_status()
        result = response.json()["result"]
        assert not result["isError"]
        assert json.loads(result["content"][0]["text"]) == {
            "state": "disconnected", "asepriteVersion": None, "pluginVersion": None,
            "serverVersion": package_version("aseprite-mcp"), "transport": "streamable_http",
        }


@pytest.mark.asyncio
async def test_host_and_origin():
    async with service() as (client, _):
        for headers, status in [({"Host": "example.org"}, 421), ({"Origin": "http://example.org"}, 403)]:
            response = await client.post("/mcp", json={}, headers=headers)
            assert response.status_code == status
        await initialize(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("hostname", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("host_port", ["", ":80"])
@pytest.mark.parametrize("origin_port", ["", ":80"])
async def test_port_80_host_and_origin(hostname, host_port, origin_port):
    app = create_app(editor_port=0, http_port=80)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"http://{hostname}",
        headers={
            "Accept": "application/json, text/event-stream",
            "Host": f"{hostname}{host_port}",
            "Origin": f"http://{hostname}{origin_port}",
        },
    ) as client:
        await initialize(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", ["session_delete", "lost_posts"])
async def test_disconnect_cancels_queued_work_and_drains_dispatched_canvas(monkeypatch, disconnect):
    # Signal when the queued request has reached the server, independently
    # of how quickly the HTTP client has finished writing its POST.
    queued = asyncio.Event()
    original = MCPServer.call_tool

    def observe_registration(self, *args, **kwargs):
        register = original(self, *args, **kwargs)

        def decorate(fn):
            async def observe(name, arguments):
                if name == "undo":
                    queued.set()
                return await fn(name, arguments)
            return register(observe)
        return decorate

    monkeypatch.setattr(MCPServer, "call_tool", observe_registration)
    async with service() as (client, port), connect(f"ws://127.0.0.1:{port}", origin=f"ws://127.0.0.1:{port}") as editor:
        first, second = await initialize(client), await initialize(client)
        drawing = asyncio.create_task(call(client, first, 2, "get_canvas_image"))
        cmd = json.loads(await asyncio.wait_for(editor.recv(), 2))
        path = Path(cmd["params"]["path"])
        queued_call = asyncio.create_task(call(client, first, 3, "undo"))
        await asyncio.wait_for(queued.wait(), 2)
        if disconnect == "session_delete":
            (await client.delete("/mcp", headers=first)).raise_for_status()
        else:
            queued_call.cancel()
            drawing.cancel()
            await asyncio.gather(drawing, queued_call, return_exceptions=True)
        following = asyncio.create_task(call(client, second, 2, "list_layers"))
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(editor.recv(), 0.1)
        assert path.exists()
        path.write_bytes(b"test png")
        await editor.send(json.dumps({"id": cmd["id"], "ok": True, "result": "saved"}))
        next_cmd = json.loads(await asyncio.wait_for(editor.recv(), 2))
        assert next_cmd["tool"] == "list_layers"
        assert not path.exists()
        await editor.send(json.dumps({"id": next_cmd["id"], "ok": True, "result": "layers"}))
        assert (await following).json()["result"]["content"][0]["text"] == "layers"
        if disconnect == "session_delete":
            await asyncio.gather(drawing, queued_call)

@pytest.mark.asyncio
async def test_uncertain_edit_is_not_replayed_on_editor_reconnect():
    async with service() as (client, port):
        headers = await initialize(client)
        async with connect(f"ws://127.0.0.1:{port}") as original:
            edit = asyncio.create_task(call(client, headers, 2, "undo"))
            assert json.loads(await asyncio.wait_for(original.recv(), 2))["tool"] == "undo"
        assert (await edit).json()["result"]["isError"]
        async with connect(f"ws://127.0.0.1:{port}") as replacement:
            later = asyncio.create_task(call(client, headers, 3, "list_layers"))
            cmd = json.loads(await asyncio.wait_for(replacement.recv(), 2))
            assert cmd["tool"] == "list_layers"
            await replacement.send(json.dumps({"id": cmd["id"], "ok": True, "result": "layers"}))
            assert (await later).json()["result"]["content"][0]["text"] == "layers"
