"""Isolated data parser; stdout is exactly one bounded JSON result."""
import json
from pathlib import Path
import resource
import sys
resource.setrlimit(resource.RLIMIT_NPROC,(0,0))
resource.setrlimit(resource.RLIMIT_CPU,(20,25))
resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
sys.path.insert(0,str(Path(__file__).parent))
from local_agent.document_formats import parse,FormatError
try:
    value=parse(sys.argv[1],sys.argv[2])
    print(json.dumps(value,ensure_ascii=False))
except (FormatError,ValueError,KeyError,IndexError,OSError) as exc:
    print(json.dumps(dict(error=str(exc) if isinstance(exc,FormatError) else 'Dokument konnte nicht verarbeitet werden.')))
    raise SystemExit(1)
