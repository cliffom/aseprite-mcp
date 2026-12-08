"""Foreground Streamable HTTP service sharing a single live editor."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import anyio
import mcp.types as types
import uvicorn
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Route
from websockets.asyncio.server import ServerConnection, serve

from . import server


async def editor_connection(ws: ServerConnection) -> None:
    if ws.request is None or ws.request.path != "/":
        await ws.close(1008, "Unknown editor endpoint")
        return
    await server.ws_handler(ws)


def create_app(editor_port: int, http_port: int) -> Starlette:
    mcp = Server("aseprite-mcp")
    mcp.list_tools()(server.list_tools)
    editor_lock = asyncio.Lock()

    @mcp.call_tool()
    async def call(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        async with editor_lock:
            # A lost POST can leave its MCP session alive. Drop queued work
            # before dispatch even if the client never sent a session DELETE.
            if await mcp.request_context.request.is_disconnected():
                return server._error("Client disconnected before editor dispatch")
            # MCP cancellation can abandon the reply, but must let the editor
            # finish and canvas cleanup run before another client takes the lock.
            with anyio.CancelScope(shield=True):
                return await server.call_tool(name, arguments, transport="streamable_http")

    loopback_hosts = ["127.0.0.1", "localhost"]
    hosts = [f"{host}:{http_port}" for host in loopback_hosts]
    if http_port == 80:
        hosts.extend(loopback_hosts)
    manager = StreamableHTTPSessionManager(
        mcp, json_response=True,
        security_settings=TransportSecuritySettings(
            allowed_hosts=hosts, allowed_origins=[f"http://{host}" for host in hosts],
        ),
    )

    @asynccontextmanager
    async def lifespan(app: Starlette):
        # Aseprite sends its own WebSocket URL as Origin on macOS.
        origins = [None, f"ws://127.0.0.1:{editor_port}"]
        async with serve(editor_connection, "127.0.0.1", editor_port, origins=origins, max_size=None):
            async with manager.run():
                yield

    endpoint = Route("/mcp", manager.asgi_app, methods=["GET", "POST", "DELETE"])
    return Starlette(routes=[endpoint], lifespan=lifespan)


async def http_main(editor_port: int, http_port: int) -> None:
    config = uvicorn.Config(
        create_app(editor_port, http_port), host="127.0.0.1", port=http_port,
        ws="none", proxy_headers=False, timeout_graceful_shutdown=server.TOOL_TIMEOUT + 1,
    )
    service = uvicorn.Server(config)
    await service.serve()
    if not service.started:
        raise RuntimeError("HTTP service failed to start; see the startup log")
