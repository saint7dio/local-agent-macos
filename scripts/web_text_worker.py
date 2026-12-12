"""Fixed offline static extractor, launched only inside the web parser profile."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_agent.web_text import extract
from local_agent.store import StoreError

if __name__ == '__main__':
    try:
        source = Path(sys.argv[1])
        if source.stat().st_size > 512 * 1024: raise StoreError('Webantwort zu groß.')
        value = extract(source.read_bytes(), sys.argv[2])
        print(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except StoreError as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False)); sys.exit(1)
    except Exception:
        print(json.dumps(dict(error='Webtext konnte nicht sicher extrahiert werden.'))); sys.exit(1)
