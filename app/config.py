"""Settings from the environment. All data (database, files, backups) lives in DATA_DIR."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ECM_DATA_DIR", BASE_DIR.parent / "data")).resolve()
MEDIA_DIR = DATA_DIR / "media"
BACKUP_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "ecm.sqlite3"
BACKUP_KEEP = int(os.environ.get("ECM_BACKUP_KEEP", "30"))
MAX_UPLOAD_MB = int(os.environ.get("ECM_MAX_UPLOAD_MB", "60"))
RATES_AUTO = os.environ.get("ECM_RATES_AUTO", "1") != "0"  # "0": do not download exchange rates every day
# The MCP server (app/mcp) as the internet sees it, e.g. https://opi.tail1234.ts.net (Tailscale Funnel);
# empty: taken from the request. And the site's address in the home network, for links in its answers.
PUBLIC_URL = os.environ.get("ECM_PUBLIC_URL", "").strip().rstrip("/")
SITE_URL = os.environ.get("ECM_SITE_URL", "").strip().rstrip("/")

for d in (DATA_DIR, MEDIA_DIR, MEDIA_DIR / "photos", MEDIA_DIR / "files", BACKUP_DIR):
    d.mkdir(parents=True, exist_ok=True)
