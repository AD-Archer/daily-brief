"""Send-to-Kindle: email the EPUB to your @kindle.com address.

The SMTP_USER address must be on your Amazon "Approved Personal Document E-mail List".
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any


def send_to_kindle(cfg: dict[str, Any], epub_path: Path, subject: str) -> None:
    k = ((cfg.get("delivery") or {}).get("kindle")) or {}
    missing = [f for f in ("to", "smtp_host", "smtp_user", "smtp_password") if not k.get(f)]
    if missing:
        raise SystemExit(f"Send-to-Kindle not configured, missing: {', '.join(missing)}")
    msg = EmailMessage()
    msg["From"] = k["smtp_user"]
    msg["To"] = k["to"]
    msg["Subject"] = subject
    msg.set_content("Your daily brief is attached.")
    msg.add_attachment(epub_path.read_bytes(), maintype="application", subtype="epub+zip", filename=epub_path.name)
    with smtplib.SMTP(k["smtp_host"], int(k.get("smtp_port") or 587), timeout=60) as s:
        s.starttls()
        s.login(k["smtp_user"], k["smtp_password"])
        s.send_message(msg)
