"""Run Aider only inside the fixed demo sandbox, with no inherited credentials."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "runtime/aider/bin/python"
MODELS = {"14b": "qwen2.5-coder:14b-instruct-q4_K_M",
          "7b": "qwen2.5-coder:7b-instruct-q4_K_M"}


def sandbox_command(command):
    values = {
        "PYTHON": str(PYTHON.resolve().parent.parent),
        "RUNTIME": str(ROOT / "runtime/aider"),
        "CONFIG": str(ROOT / "config"),
        "SCRIPTS": str(ROOT / "scripts"),
        "DEMO": str(ROOT / "demo"),
        "AGENT_HOME": str(ROOT / "state/agent-home"),
        "TEMP": str(ROOT / "state/tmp"),
        "LOGS": str(ROOT / "logs"),
    }
    args = ["/usr/bin/sandbox-exec"]
    for key, value in values.items():
        args += ["-D", f"{key}={value}"]
    return args + ["-f", str(ROOT / "config/agent.sb"), *command]


def environment():
    env = {
        "PATH": f"{ROOT}/runtime/aider/bin:/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "DEVELOPER_DIR": "/Library/Developer/CommandLineTools",
        "HOME": str(ROOT / "state/agent-home"),
        "TMPDIR": str(ROOT / "state/tmp"),
        "USER": "local-agent", "LOGNAME": "local-agent",
        "LANG": "en_US.UTF-8", "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OLLAMA_API_BASE": "http://127.0.0.1:11436",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "TIKTOKEN_CACHE_DIR": str(ROOT / "state/agent-home/tiktoken"),
        "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1", "AIDER_ANALYTICS_DISABLE": "true",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Local Coding Agent",
        "GIT_AUTHOR_EMAIL": "local-agent@localhost",
        "GIT_COMMITTER_NAME": "Local Coding Agent",
        "GIT_COMMITTER_EMAIL": "local-agent@localhost",
        "STREAMLIT_SERVER_ADDRESS": "127.0.0.1",
        "STREAMLIT_SERVER_PORT": "7860",
        "STREAMLIT_SERVER_HEADLESS": "true",
        "STREAMLIT_SERVER_FILE_WATCHER_TYPE": "none",
        "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
    }
    # Only a validated correlation ID is inherited, never arbitrary credentials.
    if os.environ.get("LOCAL_AGENT_JOB_ID"):
        import uuid
        env["LOCAL_AGENT_JOB_ID"] = str(uuid.UUID(os.environ["LOCAL_AGENT_JOB_ID"]))
    return env


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "--browser"
    if mode == "--probe":
        cmd = [str(PYTHON), str(ROOT / "scripts/sandbox_probe.py")]
    elif mode == "--test":
        cmd = [str(PYTHON), str(ROOT / "scripts/run_tests.py")]
    elif mode in {"--browser", "--task", "--check"}:
        model = MODELS.get(sys.argv[2] if len(sys.argv) > 2 else "7b")
        if model is None:
            raise SystemExit("Only 14b and 7b local models are approved")
        # The safety probe is required on every start. No fallback to unsandboxed execution.
        check = subprocess.run(sandbox_command([str(PYTHON), str(ROOT / "scripts/sandbox_probe.py")]),
                               cwd=ROOT / "demo", env=environment())
        if check.returncode:
            raise SystemExit("Sandbox check failed; agent was not started")
        cmd = [str(PYTHON), "-m", "aider", "--config", str(ROOT / "config/aider.yml"),
               "--model-settings-file", str(ROOT / "config/models.yml"),
               "--model-metadata-file", str(ROOT / "config/model-metadata.json"),
               "--model", f"ollama_chat/{model}",
               "--chat-history-file", str(ROOT / "logs/chat-history.md"),
               "--input-history-file", str(ROOT / "logs/input-history"),
               "--llm-history-file", str(ROOT / "logs/llm-history.jsonl"), "names.py"]
        if mode == "--browser":
            cmd = [str(PYTHON), str(ROOT / "scripts/browser.py"), *cmd[3:]]
        elif mode == "--check":
            cmd += ["--exit", "--yes-always"]
        else:
            if len(sys.argv) != 4:
                raise SystemExit('Usage: agent.py --task 14b "task description"')
            cmd += ["--yes-always", "--message", sys.argv[3]]
    else:
        raise SystemExit("Use --browser, --task, --check, --probe or --test")
    os.chdir(ROOT / "demo")
    os.execve("/usr/bin/sandbox-exec", sandbox_command(cmd), environment())


if __name__ == "__main__":
    main()
