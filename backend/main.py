import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env.local", override=False)

DATA = Path(os.environ.get("ORGANIZER_DATA_DIR", ROOT / ".data"))
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)

from .app import create_app
app = create_app(DATA)
