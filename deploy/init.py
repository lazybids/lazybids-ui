"""Generate private loopback demo settings once, without printing credentials."""

import os
from pathlib import Path
from secrets import token_urlsafe

root = Path(__file__).parent.resolve()
password = token_urlsafe(32)
settings = {
    "POSTGRES_PASSWORD": password,
    "KC_BOOTSTRAP_ADMIN_PASSWORD": token_urlsafe(32),
    "LAZYBIDS_CLIENT_SECRET": token_urlsafe(32),
    "LAZYBIDS_SESSION_SECRET": token_urlsafe(48),
    "LAZYBIDS_CLIENT_ID": "lazybids-web",
    "LAZYBIDS_AUDIENCE": "lazybids-api",
    "LAZYBIDS_ORIGIN": "http://127.0.0.1:8000",
    "LAZYBIDS_ISSUER": "http://127.0.0.1:18080/realms/lazybids",
    "LAZYBIDS_DATABASE_URL": f"postgresql+psycopg://lazybids:{password}@127.0.0.1:55432/lazybids",
    "LAZYBIDS_DATA_PATH": str(root / "managed"),
    "LAZYBIDS_READ_ROOT": str(root / "studies"),
    "LAZYBIDS_ADMINS": "",
    "LAZYBIDS_AUDITORS": "",
    "LAZYBIDS_MODE": "oidc",
}
fd = os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as out:
    for key, value in settings.items():
        out.write(f"{key}={value}\n")
for folder in ("managed", "studies"):
    (root / folder).mkdir(exist_ok=True, mode=0o700)
