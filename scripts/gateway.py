"""Local inference-only gateway; never expose Ollama administration to agents."""
import http.client
import json
import html
from pathlib import Path
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from agent import ROOT, environment, sandbox_command

MODELS = {"qwen2.5-coder:14b-instruct-q4_K_M", "qwen2.5-coder:7b-instruct-q4_K_M"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # Prompts and responses belong in the agent's local review logs.

    def error(self, status, message):
        data = json.dumps({"error": message}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.forward()

    def do_POST(self):
        self.forward()

    def forward(self):
        host = self.headers.get("Host", "")
        if host not in {"127.0.0.1:11436", "localhost:11436"}:
            return self.error(403, "Host rejected")
        # No browser-origin calls: this port is exclusively for the local agent.
        if self.headers.get("Origin"):
            return self.error(403, "Browser-origin requests rejected")
        if self.command == "GET" and self.path == "/review":
            return self.review()
        allowed = {"GET": {"/api/tags", "/api/version", "/api/ps"},
                   "POST": {"/api/chat", "/api/generate", "/api/show"}}
        if self.path not in allowed.get(self.command, set()):
            return self.error(403, "Only local inference endpoints are allowed")
        data = None
        if self.command == "POST":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 262144:
                    return self.error(413, "Request size rejected")
                body = json.loads(self.rfile.read(size))
                model = body.get("model") or body.get("name")
                if model not in MODELS:
                    return self.error(403, "Model is not approved")
                body["model"] = model
                if self.path in {"/api/chat", "/api/generate"}:
                    body["options"] = {"num_ctx": 4096, "num_predict": 1024,
                                       "temperature": 0.1}
                    body["keep_alive"] = "2m"
                data = json.dumps(body).encode()
            except (ValueError, TypeError, AttributeError):
                return self.error(400, "Malformed request")
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=300)
        started = False
        try:
            conn.request(self.command, self.path, data, {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            started = True
            self.close_connection = True
            while chunk := response.read1(16384):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not started:
                self.error(502, "Local Ollama unavailable")
        finally:
            conn.close()

    def review(self):
        def read(relative):
            path = ROOT / relative
            return path.read_text(errors="replace")[-250000:] if path.exists() else "Noch kein Protokoll."

        # Git reads untrusted repo configuration, so it too runs in the agent sandbox.
        git = "/Library/Developer/CommandLineTools/usr/bin/git"
        history = subprocess.run(sandbox_command([git, "--no-pager", "log", "-n", "10", "-p",
                                 "--no-ext-diff", "--no-textconv"]), cwd=ROOT / "demo",
                                 env=environment(), capture_output=True, text=True, timeout=10)
        sections = [("Änderungen und Commits", history.stdout or history.stderr),
                    ("Letzter unbeaufsichtigter Auftrag und Tests", read("logs/demo-agent-task.log")),
                    ("Gespeicherter Chatverlauf", read("logs/chat-history.md")),
                    ("Aktueller Demo-Code", read("demo/names.py"))]
        for path in sorted((ROOT / "evidence/jobs").glob("job-*.log"), reverse=True)[:5]:
            sections.append((f"Archivierter Auftrag · {path.name}", path.read_text(errors="replace")[-250000:]))
        content = "".join(f"<details open><summary>{html.escape(title)}</summary><pre>{html.escape(value)}</pre></details>"
                          for title, value in sections)
        page = ('<!doctype html><html lang="de"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Lokaler Coding-Agent · Review</title><style>'
                'body{font:16px system-ui;max-width:1100px;margin:32px auto;padding:0 20px;background:#f6f7f9;color:#16202a}'
                'a{color:#174fa3}details{margin:20px 0;padding:18px;background:white;border:1px solid #d8dde5;border-radius:10px}'
                'summary{font-weight:650;cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.6 monospace}'
                '</style><h1>Lokaler Coding-Agent · Review</h1>'
                '<p>Workspace: <strong>demo/</strong> · Standard: Qwen2.5-Coder 7B Q4_K_M · Kontext: 4096 Tokens</p>'
                '<p><a href="http://127.0.0.1:7860">Coding-Oberfläche öffnen</a> · '
                '<a href="/review">Review aktualisieren</a></p>'
                '<p>Hier siehst du gespeicherte Ergebnisse auch nach einem Neustart. Tests und Änderungen vor der Übernahme prüfen.</p>'
                + content + '</html>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(page)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 11436), Handler).serve_forever()
