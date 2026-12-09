"""后台启动小柴后端 + 前端，并等待两者就绪。"""

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request

ROOT = r"C:\Users\Administrator\Desktop\anyclaw-feat-langgraph-harness-web"
WEB = os.path.join(ROOT, "web")
ANYCLAW = os.path.join(ROOT, ".venv", "Scripts", "anyclaw.exe")
DOCS = os.path.join(ROOT, "docs")
RESULT = os.path.join(DOCS, "_servers_result.txt")

# Windows: DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
FLAGS = 0x00000008 | 0x00000200


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def reachable(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


lines = []

# 后端
if port_open(8000):
    lines.append("BACKEND: already running on 8000 (reused)")
elif not os.path.exists(ANYCLAW):
    lines.append("BACKEND: ERROR - anyclaw.exe not found at " + ANYCLAW)
else:
    log = open(os.path.join(DOCS, "_backend.log"), "w", encoding="utf-8")
    proc = subprocess.Popen(
        [ANYCLAW, "web", "--port", "8000"],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=FLAGS,
    )
    lines.append(f"BACKEND: started pid={proc.pid}")

# 前端
if port_open(5173):
    lines.append("FRONTEND: already running on 5173 (reused)")
else:
    log = open(os.path.join(DOCS, "_frontend.log"), "w", encoding="utf-8")
    proc = subprocess.Popen(
        "npm.cmd run dev",
        cwd=WEB,
        shell=True,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=FLAGS,
    )
    lines.append(f"FRONTEND: started pid={proc.pid}")

# 等待就绪
deadline = time.time() + 45
backend_ok = frontend_ok = False
while time.time() < deadline:
    if not backend_ok:
        backend_ok = reachable("http://127.0.0.1:8000/api/health")
    if not frontend_ok:
        frontend_ok = reachable("http://localhost:5173/")
    if backend_ok and frontend_ok:
        break
    time.sleep(1)

lines.append("BACKEND HEALTH: " + ("OK" if backend_ok else "TIMEOUT"))
lines.append("FRONTEND 5173: " + ("OK" if frontend_ok else "TIMEOUT"))

if backend_ok:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:8000/api/finance/summary", timeout=5
        ) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        lines.append(
            "LEDGER DATA: "
            + json.dumps(
                {
                    "count": data["transaction_count"],
                    "expense": data["total_expense"]["yuan_text"],
                    "balance": data["balance"]["yuan_text"],
                },
                ensure_ascii=False,
            )
        )
    except Exception as exc:
        lines.append("LEDGER DATA ERROR: " + repr(exc))

with open(RESULT, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines))

print("SERVERS STARTED")
