"""Official Python SDK on both sides of a stateless Streamable HTTP transport."""

import logging
from contextlib import asynccontextmanager

import httpx
from anyio import to_thread
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import commerce, store

server = Server("Twiggy")
definitions = [
    types.Tool(
        name=name,
        description=fn.__doc__,
        inputSchema=req.model_json_schema(),
        outputSchema=res.model_json_schema(),
    )
    for name, (req, res, fn, _) in commerce.COMMANDS.items()
]


@server.list_tools()
async def list_tools():
    return definitions


@server.call_tool()
async def call_tool(name, arguments):
    if name not in commerce.COMMANDS:
        raise ValueError("Unknown tool")
    user = server.request_context.request.state.user
    try:
        return await to_thread.run_sync(commerce.execute, user, name, arguments)
    except (store.Rejected, ValueError):
        raise
    except Exception:
        logging.getLogger(__name__).exception("Commerce exception")
        raise RuntimeError("Commerce request failed.") from None


def manager(hosts, origins):
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    return StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        security_settings=security,
        max_request_body_size=65536,
    )


class MCPRoute:
    async def __call__(self, scope, receive, send):
        request = Request(scope)
        try:
            request.state.user = await to_thread.run_sync(
                store.identify, request.headers.get("authorization", "")
            )
        except store.Rejected as e:
            return await JSONResponse(
                {"detail": str(e)}, 401, headers={"WWW-Authenticate": "Bearer"}
            )(scope, receive, send)
        await request.app.state.manager.handle_request(scope, receive, send)


@asynccontextmanager
async def client(endpoint, token, app=None):
    # Genie exercises /mcp in-process. The smoke test uses a real socket instead.
    transport = httpx.ASGITransport(app=app) if app else None
    http = httpx.AsyncClient(
        headers={"Authorization": "Bearer " + token},
        transport=transport,
        timeout=25,
        trust_env=False,
    )
    async with (
        http,
        streamable_http_client(endpoint, http_client=http, terminate_on_close=False) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        yield session
