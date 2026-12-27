"""HTTP entry point. One replica, one persistent SQLite volume."""

import asyncio
import json
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Body, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route

from . import agent, commerce, groups, protocol, store
from . import models as m

public = [
    v.strip()
    for v in (
        os.getenv("PUBLIC_HOST", ""),
        os.getenv("RENDER_EXTERNAL_HOSTNAME", ""),
        os.getenv("RAILWAY_PUBLIC_DOMAIN", ""),
    )
    if v.strip()
]
local = ["localhost", "127.0.0.1", "[::1]"]
hosts = local + [v + ":*" for v in local] + public
origins = ["http://" + v for v in hosts if v not in public] + ["https://" + v for v in public]
origins += list(filter(None, os.getenv("EXTRA_ORIGINS", "").split(",")))


@asynccontextmanager
async def lifespan(app):
    store.setup()
    app.state.manager = protocol.manager(hosts, origins)
    async with app.state.manager.run():
        yield


app = FastAPI(title="Twiggy Commerce", version="1.0.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=local + [h.split(":")[0] for h in public])
app.router.routes.append(Route("/mcp", protocol.MCPRoute(), methods=["GET", "POST", "DELETE"]))

attempts = defaultdict(deque)


@app.middleware("http")
async def basic_limits(req, call_next):
    if req.method == "POST" and req.url.path in ("/api/signup", "/api/login", "/api/eval/token"):
        key = (req.client.host if req.client else "local", req.url.path)
        queue = attempts[key]
        now = time.monotonic()
        while queue and now - queue[0] > 60:
            queue.popleft()
        if len(queue) >= (240 if key[1] == "/api/eval/token" else 15):
            return JSONResponse({"detail": "Try again in a minute."}, 429)
        queue.append(now)
    response = await call_next(req)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if req.url.path.startswith(("/api/", "/mcp")):
        response.headers["Cache-Control"] = "no-store"
    if req.url.path == "/":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        )
    return response


@app.exception_handler(store.Rejected)
async def rejected(req, exc):
    return JSONResponse({"detail": str(exc)}, exc.status)


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    # Do not echo passwords or request bodies.
    return JSONResponse(
        {
            "detail": " / ".join(str(x) for x in exc.errors()[0]["loc"])
            + ": "
            + exc.errors()[0]["msg"]
        },
        422,
    )


bearer = HTTPBearer(auto_error=False)


def current(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    return store.identify("Bearer " + auth.credentials if auth else "")


User = Annotated[int, Depends(current)]


@app.get("/health")
def health():
    with store.transaction() as db:
        return {
            "restaurants": db.execute("SELECT count(*) FROM restaurants").fetchone()[0],
            "dishes": db.execute("SELECT count(*) FROM dishes").fetchone()[0],
        }


@app.post("/api/eval/token")
def eval_token(profile: m.Profile):
    return store.create(profile)


@app.post("/api/signup")
def signup(account: m.Signup):
    return store.create(account.profile, account)


@app.post("/api/login")
def login(account: m.Credentials):
    return store.login(account)


@app.post("/api/logout")
def logout(req: Request, user: User):
    with store.transaction(True) as db:
        db.execute(
            "DELETE FROM sessions WHERE digest=?",
            (store.digest(req.headers["authorization"].split(" ", 1)[1]),),
        )
    return {"ok": True}


@app.get("/api/profile")
def me(user: User):
    with store.transaction() as db:
        return store.profile(db, user)


@app.put("/api/profile")
def change(user: User, profile: m.Profile):
    return store.change_profile(user, profile)


def register(name, req, res):
    empty_body = Body(default_factory=dict)

    def handler(user: User, body: req = empty_body):
        try:
            return commerce.execute(user, name, body)
        except ValueError as e:
            raise store.Rejected(str(e), 422)

    app.post("/api/" + name, name=name, response_model=res)(handler)


for name, (req, res, _, _) in commerce.COMMANDS.items():
    register(name, req, res)


@app.post("/api/group")
def invite(user: User):
    return groups.share(user)


@app.delete("/api/group")
def end_group(user: User):
    return groups.close(user)


@app.post("/api/group/menu")
def shared_menu(body: groups.Invitation):
    return groups.visit(body)


@app.post("/api/group/add")
def join_order(body: groups.Addition):
    return groups.visit(body)


@app.get("/api/orders")
def history(user: User):
    return commerce.orders(user)


@app.get("/api/orders/{order_id}/events")
async def events(order_id: str, user: User):
    await run_in_threadpool(commerce.execute, user, "track_order", {"order_id": order_id})

    async def stream():
        last = None
        while True:
            order = await run_in_threadpool(
                commerce.execute, user, "track_order", {"order_id": order_id}
            )
            if order["status"] != last:
                last = order["status"]
                yield "event: status\ndata: " + json.dumps(order) + "\n\n"
            if last in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/")
def page():
    return FileResponse(store.ROOT / "web/index.html")


app.mount("/static", StaticFiles(directory=store.ROOT / "web"), name="static")


@app.post("/api/chat")
async def message(req: Request, user: User, body: agent.Message):
    return agent.chat(req, user, body)
