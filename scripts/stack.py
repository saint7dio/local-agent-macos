"""Start/stop only this workspace's local processes. No login item or global install."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state/processes.json"
SPECS = [
    ("ollama", 11434, [str(ROOT / "runtime/ollama/ollama"), "serve"], "/api/version"),
    ("gateway", 11436, ["/usr/bin/python3", str(ROOT / "scripts/gateway.py")], "/api/version"),
    ("browser", 7860, ["/usr/bin/python3", str(ROOT / "scripts/agent.py"), "--browser", "7b"], "/_stcore/health"),
]


def records():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def owned(name, pid):
    result = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="],
                            capture_output=True, text=True)
    markers = {"ollama": ["/runtime/ollama/ollama serve"], "gateway": ["/scripts/gateway.py"],
               "browser": ["-m aider", "/scripts/agent.py --browser", "/scripts/browser.py"]}[name]
    return str(ROOT) in result.stdout and any(marker in result.stdout for marker in markers)


def occupied(port):
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) == 0


def stop():
    data = records()
    for name in ["browser", "gateway", "ollama"]:
        pid = data.get(name)
        if not pid or not owned(name, pid):
            continue
        if os.getpgid(pid) != pid:
            raise SystemExit(f"Unexpected process group for {name}; stopped without signalling it")
        os.killpg(pid, signal.SIGTERM)
        print(f"Stopped {name} ({pid})")
    for _ in range(30):
        if not any(occupied(port) for _, port, _, _ in SPECS):
            break
        time.sleep(0.1)
    STATE.write_text("{}\n")


def stop_browser():
    pid = records().get("browser")
    if pid and owned("browser", pid) and os.getpgid(pid) == pid:
        os.killpg(pid, signal.SIGTERM)
        for _ in range(100):
            if not occupied(7860):
                return
            time.sleep(0.1)
        raise RuntimeError("Coding-Oberfläche konnte nicht pausiert werden")
    if occupied(7860):
        raise RuntimeError("Port 7860 gehört nicht zu diesem Setup")


def start():
    data = records()
    if all(data.get(name) and owned(name, data[name]) and occupied(port) for name, port, _, _ in SPECS):
        print("Already running. Coding: http://127.0.0.1:7860 · Review: http://127.0.0.1:11436/review")
        return
    if data:
        stop()
    for name, port, _, _ in SPECS:
        if occupied(port):
            raise SystemExit(f"Port {port} already in use. No existing process was changed.")
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8",
           "HOME": str(ROOT / "state/ollama"), "TMPDIR": str(ROOT / "state/tmp"),
           "OLLAMA_MODELS": str(ROOT / "models"), "OLLAMA_HOST": "127.0.0.1:11434",
           "OLLAMA_NO_CLOUD": "1", "OLLAMA_CONTEXT_LENGTH": "4096",
           "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
           "OLLAMA_KEEP_ALIVE": "2m", "OLLAMA_FLASH_ATTENTION": "1",
           "OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_MAX_QUEUE": "2"}
    data = {}
    try:
        for name, port, command, health in SPECS:
            with (ROOT / f"logs/{name}.log").open("a") as log:
                proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        start_new_session=True)
            data[name] = proc.pid
            STATE.write_text(json.dumps(data, indent=2))
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError(f"{name} failed; see logs/{name}.log")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{health}", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError(f"{name} did not become ready")
            print(f"Running {name} on 127.0.0.1:{port}")
    except Exception:
        stop()
        raise
    print("Coding: http://127.0.0.1:7860\nReview: http://127.0.0.1:11436/review")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "start":
        from coordination import operation
        with operation():
            start()
    elif action == "stop":
        from coordination import operation
        with operation():
            stop()
    elif action == "status":
        for name, port, _, _ in SPECS:
            print(name, "running" if records().get(name) and owned(name, records()[name]) and occupied(port) else "stopped")
    else:
        raise SystemExit("Use start, stop or status")
