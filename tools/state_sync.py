#!/usr/bin/env python3
"""在 GitHub Actions 临时 runner 之间保存/恢复 muse2api 账号状态。

state/accounts.enc 是用口令（仓库 Secret MUSE_STATE_PASS）AES-256 加密的
data/accounts.json。公开仓库里只存放密文。

用法：
  python3 tools/state_sync.py restore   # 解密 state/accounts.enc -> data/accounts.json
  python3 tools/state_sync.py save      # 加密 data/accounts.json -> state/accounts.enc（不提交 git）
  python3 tools/state_sync.py loop      # 常驻：accounts.json 变化时加密并提交推送到 main
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENC = os.path.join(ROOT, "state", "accounts.enc")
SRC = os.path.join(ROOT, "data", "accounts.json")


def _pass_ok() -> bool:
    return bool(os.environ.get("MUSE_STATE_PASS"))


def _openssl(decrypt: bool, src: str, dst: str) -> None:
    cmd = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "100000", "-salt",
           "-pass", "env:MUSE_STATE_PASS", "-in", src, "-out", dst]
    if decrypt:
        cmd.insert(2, "-d")
    subprocess.run(cmd, check=True)


def restore() -> int:
    if not _pass_ok() or not os.path.isfile(ENC):
        print("state_sync: no state file or passphrase, skip restore")
        return 0
    os.makedirs(os.path.dirname(SRC), exist_ok=True)
    tmp = SRC + ".restore"
    _openssl(True, ENC, tmp)
    with open(tmp, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise SystemExit("state_sync: decrypted state is not a list")
    os.replace(tmp, SRC)
    print("state_sync: restored accounts:", len(data), "bytes:", os.path.getsize(SRC))
    return 0


def save() -> str:
    if not _pass_ok():
        raise SystemExit("state_sync: MUSE_STATE_PASS missing")
    os.makedirs(os.path.dirname(ENC), exist_ok=True)
    tmp = ENC + ".tmp"
    _openssl(False, SRC, tmp)
    os.replace(tmp, ENC)
    with open(ENC, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True)


def loop() -> int:
    _git("config", "user.email", "actions@users.noreply.github.com")
    _git("config", "user.name", "github-actions")
    last = ""
    if os.path.isfile(SRC):
        last = hashlib.sha256(open(SRC, "rb").read()).hexdigest()
    last_push = 0.0
    print("state_sync: watching", SRC, flush=True)
    while True:
        time.sleep(20)
        try:
            if not os.path.isfile(SRC):
                continue
            h = hashlib.sha256(open(SRC, "rb").read()).hexdigest()
            if h == last or time.time() - last_push < 45:
                continue
            save()
            last = h
            last_push = time.time()
            _git("add", "state/accounts.enc")
            c = _git("commit", "-m", f"state sync {int(time.time())}")
            if c.returncode != 0 and "nothing to commit" in (c.stdout + c.stderr):
                continue
            for _ in range(3):
                _git("pull", "--rebase", "-q", "origin", "main")
                p = _git("push", "-q", "origin", "HEAD:main")
                if p.returncode == 0:
                    print("state_sync: pushed", time.strftime("%FT%TZ", time.gmtime()), flush=True)
                    break
                time.sleep(3)
            else:
                print("state_sync: push failed", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("state_sync: loop error", exc, flush=True)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "restore"
    if cmd == "restore":
        sys.exit(restore())
    elif cmd == "save":
        print(save())
    elif cmd == "loop":
        sys.exit(loop())
    else:
        sys.exit("unknown command: " + cmd)