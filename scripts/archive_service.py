"""Fixed native launcher for the private archive service; no shell."""
import os
import sys
import traceback
from pathlib import Path

if __name__=='__main__':
    os.umask(0o077)
    try:
        if os.getpgrp() != os.getpid():
            os.setsid()
        from local_agent.server import main
        main()
    except Exception:
        # A private diagnostic log survives GUI launches with no terminal.
        if '--data' in sys.argv:
            directory=Path(sys.argv[sys.argv.index('--data')+1])
            if directory.is_dir() and not directory.is_symlink():
                fd=os.open(directory/'service-error.log',os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'w') as log:traceback.print_exc(file=log)
        raise
