"""One loopback server. No provider request is made at startup."""
import os
import subprocess
from pathlib import Path
from dotenv import load_dotenv
import uvicorn
ROOT=Path(__file__).resolve().parent.parent
os.chdir(ROOT)
load_dotenv(ROOT/".env.local",override=False)
if not (ROOT/"frontend"/"node_modules").is_dir():
    subprocess.run(["npm","ci","--prefix","frontend"],check=True)
subprocess.run(["npm","run","build","--prefix","frontend"],check=True)
port=int(os.environ.get("ORGANIZER_PORT","8765"))
print(f"\nProject Organizer: http://127.0.0.1:{port}\nLocal data: {os.environ.get('ORGANIZER_DATA_DIR',str(ROOT/'.data'))}\n",flush=True)
uvicorn.run("backend.main:app",host="127.0.0.1",port=port,log_level="info",access_log=False)
