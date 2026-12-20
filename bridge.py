#!/usr/bin/env python3
"""muse2api GitHub Actions 控制桥：通过 HTTP 操控登录用的 Chromium（CDP）。"""
from __future__ import annotations

import base64
import os
import subprocess
import threading
import time
import urllib.request

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cdp import CDP, http_json

KEY = os.environ.get("MUSE2API_KEY", "")
CDP_PORT = int(os.environ.get("CTL_CDP_PORT", "19333"))
PROFILE = os.environ.get("CTL_PROFILE", os.path.join(os.getcwd(), ".login-profile"))

app = FastAPI()
_state = {"proc": None, "cdp": None, "lock": threading.Lock()}


def check(req: Request):
    k = req.headers.get("x-ctl-key") or req.query_params.get("key")
    if KEY and k != KEY:
        raise HTTPException(403, "bad key")


class GotoReq(BaseModel):
    url: str
    wait: float = 4.0


class EvalReq(BaseModel):
    js: str
    await_promise: bool = False


class ClickReq(BaseModel):
    x: float | None = None
    y: float | None = None
    selector: str | None = None


@app.get("/ping")
def ping():
    return {"ok": True, "t": time.time()}


@app.post("/start")
def start(req: Request):
    check(req)
    with _state["lock"]:
        if _state["cdp"] is not None:
            try:
                _state["cdp"].js("1+1")
                return {"ok": True, "note": "already running"}
            except Exception:
                _state["cdp"] = None
        chrome = os.environ.get("MUSE2API_CHROMIUM") or "/usr/bin/google-chrome"
        os.makedirs(PROFILE, exist_ok=True)
        args = [
            chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
            "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
            "--window-size=1440,2400",
            f"--remote-debugging-port={CDP_PORT}", "--remote-allow-origins=*",
            f"--user-data-dir={PROFILE}", "about:blank",
        ]
        log = open(os.path.join(os.getcwd(), "ctlbrowser.log"), "ab")
        _state["proc"] = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        last = None
        for _ in range(90):
            try:
                lst = http_json(f"http://127.0.0.1:{CDP_PORT}/json/list")
                pages = [t for t in lst if t.get("type") == "page"]
                if pages:
                    _state["cdp"] = CDP(pages[0]["webSocketDebuggerUrl"], timeout=180)
                    _state["cdp"].send("Page.enable")
                    _state["cdp"].send("Runtime.enable")
                    return {"ok": True, "started": True, "chrome": chrome}
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(1)
        raise HTTPException(500, f"chromium start timeout: {last}")


def _cdp() -> CDP:
    if _state["cdp"] is None:
        raise HTTPException(400, "browser not started")
    return _state["cdp"]


@app.post("/goto")
def goto(req: Request, body: GotoReq):
    check(req)
    c = _cdp()
    try:
        c.send("Page.navigate", {"url": body.url})
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:200]}
    time.sleep(body.wait)
    try:
        title = c.js("document.title")
        url = c.js("location.href")
        text = c.js("document.body ? document.body.innerText.slice(0, 2000) : ''")
        return {"ok": True, "url": url, "title": title, "text": text}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:200]}


@app.post("/eval")
def ev(req: Request, body: EvalReq):
    check(req)
    c = _cdp()
    try:
        v = c.js(body.js, await_promise=body.await_promise)
        return {"ok": True, "value": v}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


@app.post("/click")
def click(req: Request, body: ClickReq):
    check(req)
    c = _cdp()
    if body.selector:
        v = c.js("(()=>{const e=document.querySelector(%r); if(!e) return null; e.click(); return 'ok';})()" % body.selector)
        return {"ok": True, "value": v}
    x, y = body.x or 0, body.y or 0
    for ev in ("mouseMoved", "mousePressed", "mouseReleased"):
        p = {"type": ev, "x": x, "y": y, "button": "left" if ev != "mouseMoved" else "none", "clickCount": 1}
        if ev == "mousePressed":
            p["buttons"] = 1
        c.send("Input.dispatchMouseEvent", p)
    return {"ok": True}


@app.get("/shot")
def shot(req: Request):
    check(req)
    c = _cdp()
    data = c.send("Page.captureScreenshot", {"format": "png"})["result"]["data"]
    return {"ok": True, "b64": data}


@app.get("/cookies")
def cookies(req: Request):
    check(req)
    c = _cdp()
    arr = c.send("Network.getAllCookies")["result"]["cookies"]
    return {"ok": True, "cookies": arr}


@app.post("/stop")
def stop(req: Request):
    check(req)
    try:
        if _state["cdp"]:
            _state["cdp"].close()
    except Exception:  # noqa: BLE001
        pass
    _state["cdp"] = None
    p = _state.get("proc")
    if p and p.poll() is None:
        p.terminate()
    return {"ok": True}