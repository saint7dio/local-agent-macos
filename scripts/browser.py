"""Launch the pinned Aider UI adapter without modifying installed packages."""
from pathlib import Path
import sys
from importlib.metadata import version

if version("aider-chat") != "0.86.0":
    raise SystemExit("Der UI-Adapter benötigt Aider 0.86.0; bitte Kompatibilität prüfen.")

credentials = Path.home() / ".streamlit/credentials.toml"
credentials.parent.mkdir(exist_ok=True)
if not credentials.exists():
    credentials.write_text('[general]\nemail = ""\n')

from streamlit.web import cli

cli.main(["run", str(Path(__file__).with_name("aider_ui.py")),
          "--server.address=127.0.0.1", "--server.port=7860", "--server.headless=true",
          "--server.fileWatcherType=none", "--browser.gatherUsageStats=false",
          "--runner.magicEnabled=false", "--client.toolbarMode=viewer", "--", *sys.argv[1:]])
