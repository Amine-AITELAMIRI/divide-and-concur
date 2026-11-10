import fcntl
import os
from pathlib import Path
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env.local", override=False)
# Avoid treating another running instance's jobs as interrupted on a second launch.
DATA=Path(os.environ.get("ORGANIZER_DATA_DIR",ROOT/".data"))
DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
_instance_lock=(DATA/".server.lock").open("a")
try:
    fcntl.flock(_instance_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    raise RuntimeError("Project Organizer is already running with this data directory. Open its existing browser window.") from None
from .app import create_app
app = create_app(DATA)
