"""Initialize only the mounted data directory, then drop all root privileges."""
import os
from pathlib import Path
from dotenv import load_dotenv
# Render mounts secret files for root. Read them before dropping privileges;
# pass values through the process environment without copying or logging them.
load_dotenv('/etc/secrets/organizer.env', override=False)
if os.geteuid()==0:
    p=Path('/data');p.mkdir(exist_ok=True);os.chown(p,10001,10001);os.chmod(p,0o700)
    os.setgroups([]);os.setgid(10001);os.setuid(10001)
os.execvp('python',['python','-m','scripts.serve'])
