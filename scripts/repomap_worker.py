"""Fixed static-parser worker. Never instantiates an LLM or runs project code."""
import json
from importlib.metadata import version
from pathlib import Path
import sys

PIN = '0.86.0'
BUDGET = 800


def main():
    if version('aider-chat') != PIN:
        raise ValueError('Unsupported parser version')
    names = json.loads(sys.argv[1])
    if not isinstance(names,list) or not 1 <= len(names) <= 8 or any(not isinstance(p,str) for p in names):
        raise ValueError('Invalid file list')
    root = Path.cwd().resolve()
    allowed = {str((root/name).resolve(strict=True)) for name in names}
    if any(root not in Path(p).parents or not p.endswith('.py') for p in allowed):
        raise ValueError('Invalid parser scope')
    from aider.repomap import RepoMap
    cache=Path(sys.argv[2]).resolve(strict=True)

    class ByteBudget:
        def token_count(self,text):return len(text.encode('utf-8'))

    class IO:
        def __init__(self):self.warnings=0
        def read_text(self,path):
            path=Path(path).resolve(strict=True)
            if str(path) not in allowed:raise ValueError('File outside map input')
            return path.read_text(encoding='utf-8')
        def tool_output(self,*args,**kwargs):pass
        def tool_warning(self,*args,**kwargs):self.warnings+=1
        def tool_error(self,*args,**kwargs):self.warnings+=1

    class ScopedRepoMap(RepoMap):
        TAGS_CACHE_DIR=str(cache/'tags')
    io=IO();mapper=ScopedRepoMap(map_tokens=BUDGET,root=str(root),main_model=ByteBudget(),io=io,refresh='always')
    try:
        text=mapper.get_repo_map([],sorted(allowed)) or ''
        if not text.strip() or len(text.encode())>BUDGET:raise ValueError('Map has no bounded result')
        print(json.dumps(dict(version=1,engine='aider-repomap',engine_version=PIN,text=text,
                              map_budget_bytes=BUDGET,budget_unit='utf8_bytes',warnings_count=io.warnings),ensure_ascii=False))
    finally:mapper.TAGS_CACHE.close()


if __name__ == '__main__':
    try:main()
    except Exception:
        print('Static project overview could not be generated.',file=sys.stderr)
        raise SystemExit(1)
