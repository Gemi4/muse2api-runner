#!/usr/bin/env python3
"""muse2api GitHub Actions 控制桥：通过 HTTP 或 GitHub 文件队列操控登录用的 Chromium（CDP）。"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time

import requests as rq
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from cdp import CDP, http_json

KEY = os.environ.get("MUSE2API_KEY", "")
CDP_PORT = int(os.environ.get("CTL_CDP_PORT", "19333"))
PROFILE = os.environ.get("CTL_PROFILE", os.path.join(os.getcwd(), ".login-profile"))
GH_TOKEN = os.environ.get("GH_TOKEN", "")
GH_REPO = os.environ.get("GH_REPO", "")
GH_POLL = float(os.environ.get("GH_POLL", "4"))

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


# ---------------- core ops ----------------
def op_start():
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
        for _ in range(60):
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
        return {"ok": False, "err": f"chromium start timeout: {last}"}


def _cdp() -> CDP | None:
    return _state["cdp"]


def op_goto(url: str, wait: float = 4.0):
    c = _cdp()
    if c is None:
        return {"ok": False, "err": "browser not started"}
    try:
        c.send("Page.navigate", {"url": url})
        time.sleep(wait)
        return {"ok": True, "url": c.js("location.href"), "title": c.js("document.title"),
                "text": c.js("document.body ? document.body.innerText.slice(0, 2000) : ''")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


def op_eval(js: str, await_promise: bool = False):
    c = _cdp()
    if c is None:
        return {"ok": False, "err": "browser not started"}
    try:
        return {"ok": True, "value": c.js(js, await_promise=await_promise)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


def op_shot():
    c = _cdp()
    if c is None:
        return {"ok": False, "err": "browser not started"}
    try:
        data = c.send("Page.captureScreenshot", {"format": "png"})["result"]["data"]
        return {"ok": True, "b64": data}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


def op_cookies():
    c = _cdp()
    if c is None:
        return {"ok": False, "err": "browser not started"}
    try:
        arr = c.send("Network.getAllCookies")["result"]["cookies"]
        return {"ok": True, "cookies": arr}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


def op_stop():
    try:
        if _state["cdp"] is not None:
            _state["cdp"].close()
    except Exception:  # noqa: BLE001
        pass
    _state["cdp"] = None
    p = _state.get("proc")
    if p and p.poll() is None:
        p.terminate()
    return {"ok": True}


def op_httpget(url: str, timeout: float = 20.0):
    try:
        r = rq.get(url, timeout=timeout)
        return {"ok": True, "status": r.status_code, "text": r.text[:800]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "err": str(exc)[:300]}


def run_op(cmd: dict) -> dict:
    op = cmd.get("op")
    args = cmd.get("args") or {}
    if op == "start":
        return op_start()
    if op == "goto":
        return op_goto(args.get("url", "about:blank"), float(args.get("wait", 4.0)))
    if op == "eval":
        return op_eval(args.get("js", "1"), bool(args.get("await_promise", False)))
    if op == "shot":
        return op_shot()
    if op == "cookies":
        return op_cookies()
    if op == "stop":
        return op_stop()
    if op == "ping":
        return {"ok": True, "pong": True, "t": time.time()}
    if op == "httpget":
        return op_httpget(args.get("url", "http://127.0.0.1:18610/healthz"), float(args.get("timeout", 20.0)))
    return {"ok": False, "err": f"unknown op {op}"}


# ---------------- HTTP endpoints ----------------
@app.get("/ping")
def ping():
    return {"ok": True, "t": time.time()}


@app.post("/start")
def start(req: Request):
    check(req)
    return op_start()


@app.post("/goto")
def goto(req: Request, body: GotoReq):
    check(req)
    return op_goto(body.url, body.wait)


@app.post("/eval")
def ev(req: Request, body: EvalReq):
    check(req)
    return op_eval(body.js, body.await_promise)


@app.get("/shot")
def shot(req: Request):
    check(req)
    return op_shot()


@app.get("/cookies")
def cookies(req: Request):
    check(req)
    return op_cookies()


@app.post("/stop")
def stop(req: Request):
    check(req)
    return op_stop()


# ---------------- GitHub file-queue loop ----------------
def _gh_headers():
    return {"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"}


def _gh_get(path: str):
    r = rq.get(f"https://api.github.com/repos/{GH_REPO}/contents/{path}",
               headers=_gh_headers(), timeout=20)
    if r.status_code == 200:
        j = r.json()
        return base64.b64decode(j.get("content", "")).decode("utf-8", "ignore"), j.get("sha")
    return None, None


def _gh_put(path: str, text: str, sha: str | None, msg: str):
    body = {"message": msg, "content": base64.b64encode(text.encode()).decode(), "branch": "main"}
    if sha:
        body["sha"] = sha
    r = rq.put(f"https://api.github.com/repos/{GH_REPO}/contents/{path}",
               headers=_gh_headers(), json=body, timeout=30)
    return r.status_code


def gh_loop():
    last = 0
    while True:
        try:
            ctext, csha = _gh_get("ctl/cmd.json")
            if ctext:
                cmd = json.loads(ctext)
                cid = int(cmd.get("id", 0))
                if cid != last:
                    last = cid
                    res = run_op(cmd)
                    try:
                        out = json.dumps({"id": cid, "result": res})
                        if len(out) > 900000:
                            out = json.dumps({"id": cid, "result": {"ok": res.get("ok"), "trunc": True}})
                        _, rsha = _gh_get("ctl/result.json")
                        st = _gh_put("ctl/result.json", out, rsha, f"ctl result {cid}")
                        if st not in (200, 201):
                            time.sleep(1)
                            _, rsha = _gh_get("ctl/result.json")
                            _gh_put("ctl/result.json", out, rsha, f"ctl result {cid} (retry)")
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        time.sleep(GH_POLL)


if GH_TOKEN and GH_REPO:
    threading.Thread(target=gh_loop, daemon=True).start()