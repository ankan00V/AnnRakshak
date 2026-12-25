# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""No async route does blocking work on the event loop.

An `async def` route runs on the loop itself, so a database query, a model
call or an image re-encode inside it holds up every other request on the
server — the live walk's heartbeats, the SSE streams, the officers' screens.
A plain `def` route is fine: FastAPI runs it in a worker thread. The photo
check was an async route doing all of that inline, and so were the follow-up
and the field-check answers before them; this reads the routers' source so
the next one is caught here and not in a demo.

The rule, per async route: outside a nested function, no call to `services.*`
or `vision.*`, no method on the session (`db.close()` aside — it is what an
SSE route does before it streams), and nothing handed the session as an
argument, unless it is awaited (another coroutine) or is run_in_threadpool.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ROUTERS = APP / "routers"
ROUTE_VERBS = {"get", "post", "put", "patch", "delete", "websocket"}
BLOCKING_MODULES = {"services", "vision"}
BLOCKING_NAMES = {"stt", "tts", "translate"}   # the speech provider, over the network


def _is_route(fn: ast.AsyncFunctionDef) -> bool:
    for d in fn.decorator_list:
        target = d.func if isinstance(d, ast.Call) else d
        if isinstance(target, ast.Attribute) and target.attr in ROUTE_VERBS:
            return True
    return False


def _calls_on_the_loop(fn: ast.AsyncFunctionDef):
    """Calls made by the route itself, not by functions it defines to hand off."""
    awaited: set[int] = set()
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            awaited.add(id(node.value))
        if isinstance(node, ast.Call) and id(node) not in awaited:
            yield node
        stack.extend(ast.iter_child_nodes(node))


def _blocking(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name) and f.id == "run_in_threadpool":
        return False
    if isinstance(f, ast.Name) and f.id in BLOCKING_NAMES:
        return True
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
        if f.value.id in BLOCKING_MODULES:
            return True
        if f.value.id == "db" and f.attr != "close":
            return True
    args = list(call.args) + [k.value for k in call.keywords]
    return any(isinstance(a, ast.Name) and a.id == "db" for a in args)


def test_no_async_route_blocks_the_event_loop():
    found = []
    # voice.py keeps its routes beside the provider they call.
    for path in [*sorted(ROUTERS.glob("*.py")), APP / "voice.py"]:
        tree = ast.parse(path.read_text(), filename=str(path))
        for fn in ast.walk(tree):
            if isinstance(fn, ast.AsyncFunctionDef) and _is_route(fn):
                found += [f"{path.name}:{c.lineno} {fn.name}: {ast.unparse(c.func)}(...)"
                          for c in _calls_on_the_loop(fn) if _blocking(c)]
    assert not found, "blocking calls on the event loop:\n" + "\n".join(found)


def test_the_check_would_catch_the_photo_route_as_it_was():
    """The rule itself, on the shape the photo check used to have."""
    src = '''
@router.post("/farms/{farm_id}/diagnose")
async def diagnose(farm_id, request, db, kb):
    farm = _writable_farm(db, farm_id, request)
    data = await _read_capped(image)
    return services.diagnose(db, kb, farm, data, "en")
'''
    fn = ast.parse(src).body[0]
    assert sorted(ast.unparse(c.func) for c in _calls_on_the_loop(fn) if _blocking(c)) == \
        ["_writable_farm", "services.diagnose"]
