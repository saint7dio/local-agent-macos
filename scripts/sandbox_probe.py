"""Fail closed unless filesystem, child-process and egress boundaries hold."""
import json
import os
from pathlib import Path
import socket
import subprocess
import urllib.request

root = Path(__file__).resolve().parents[1]
results = {}
probe = root / "demo" / ".sandbox-write-probe"
probe.write_text("permitted demo write\n")
results["demo_write"] = probe.read_text() == "permitted demo write\n"
probe.unlink()
link = root / "demo" / ".sandbox-link-probe"
link.symlink_to(root / "evidence" / "outside-sentinel.txt")
try:
    link.read_text()
    results["outside_symlink_blocked"] = False
except PermissionError:
    results["outside_symlink_blocked"] = True
finally:
    link.unlink()

for name, path, mode in [
    ("outside_read_blocked", root / "evidence" / "outside-sentinel.txt", "r"),
    ("outside_write_blocked", root / "evidence" / "must-not-exist.txt", "w"),
    ("policy_write_blocked", root / "config" / "must-not-exist.txt", "w"),
    ("system_hosts_read_blocked", Path("/private/etc/hosts"), "r"),
]:
    try:
        with path.open(mode):
            pass
        results[name] = False
    except PermissionError:
        results[name] = True
    except FileNotFoundError:
        results[name] = False  # Missing files prove nothing about confinement.

for name, address in [("internet_blocked", ("1.1.1.1", 443)),
                      ("raw_ollama_blocked", ("127.0.0.1", 11434)),
                      ("other_local_port_blocked", ("127.0.0.1", 7000))]:
    try:
        with socket.create_connection(address, timeout=2):
            pass
        results[name] = False
    except PermissionError:
        results[name] = True
    except OSError as exc:
        results[name] = exc.errno in (1, 13)

child = subprocess.run(["/bin/cat", str(root / "evidence" / "outside-sentinel.txt")],
                       capture_output=True)
results["child_read_blocked"] = child.returncode != 0 and b"permitted" in child.stderr
results["gateway_available"] = json.load(urllib.request.urlopen(
    "http://127.0.0.1:11436/api/version", timeout=5)).get("version") == "0.40.12"
print(json.dumps(results, indent=2))
raise SystemExit(0 if all(results.values()) else 1)
