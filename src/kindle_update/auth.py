"""Access control: the admin token for /api and /mcp, and job tokens for remote triggers.

- ADMIN_TOKEN (in .env) guards the editor API and the MCP server. On first start without one, a random token is
  generated and written to .env; only the fact and the file are printed. `ADMIN_TOKEN=off` turns the check off
  (for a server only reachable from this machine); the server then warns if it listens beyond localhost/LAN.
- Job tokens only start jobs (`POST /api/jobs/<name>/run`, `GET /run/<name>?token=…`). They're stored as SHA-256
  hashes, shown once on creation, listed masked, and revocable. A token can be limited to some jobs.
- The paper itself (/, /editions, feeds) is always public, so e-readers can fetch it.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import secrets
from pathlib import Path
from typing import Any

from dotenv import set_key

OFF_VALUES = {"off", "none", "disabled", "false", "0", "no"}
JOB_TOKEN_PREFIX = "kut_"
ANY_JOB = "*"  # scope for what any active job token may read (the control page's status)


def admin_token() -> str | None:
    """The token /api and /mcp need, or None when the check is off."""
    tok = (os.environ.get("ADMIN_TOKEN") or "").strip()
    return None if not tok or tok.lower() in OFF_VALUES else tok


def admin_mode() -> str:
    tok = (os.environ.get("ADMIN_TOKEN") or "").strip()
    return "off" if tok.lower() in OFF_VALUES else "set" if tok else "missing"


def _say(msg: str) -> None:
    print(msg, flush=True)


def ensure_admin_token(env_path: Path, log=_say) -> str:
    """Create ADMIN_TOKEN in .env if it isn't set at all. Returns 'set', 'created' or 'off'."""
    mode = admin_mode()
    if mode != "missing":
        return mode
    token = secrets.token_urlsafe(32)
    if not env_path.exists():
        env_path.touch(mode=0o600)
    set_key(str(env_path), "ADMIN_TOKEN", token, quote_mode="never")
    os.environ["ADMIN_TOKEN"] = token
    log(f"Created an admin token (ADMIN_TOKEN, ending …{token[-4:]}) in {env_path}. The settings UI asks for it; "
        "set ADMIN_TOKEN=off there to turn the check off for a localhost-only server.")
    return "created"


def is_private_host(host: str | None) -> bool:
    """True for loopback and private-network addresses (and names that resolve to them, like localhost)."""
    if not host:
        return False
    host = host.strip("[]")
    if host in ("localhost",) or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_unspecified:  # 0.0.0.0 / :: listen on every interface, public ones included
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def security_status(host: str | None) -> dict[str, Any]:
    mode = admin_mode()
    status: dict[str, Any] = {"admin_token": "off" if mode == "off" else "set" if admin_token() else "missing",
                              "host": host, "warning": None}
    if not admin_token() and host is not None and not is_private_host(host):
        where = "every network interface" if host in ("0.0.0.0", "::", "") else host
        status["warning"] = (f"The server listens on {where} without an admin token, so anyone who can reach it can "
                             "change the paper. Set ADMIN_TOKEN in .env, or listen on 127.0.0.1.")
    return status


def check_admin(given: str | None) -> bool:
    tok = admin_token()
    return tok is None or (bool(given) and secrets.compare_digest(str(given), tok))


def bearer(headers: Any) -> str:
    auth = headers.get("authorization", "") or ""
    return auth[7:].strip() if auth.lower().startswith("bearer ") else ""


# --- job tokens -----------------------------------------------------------------------------------------


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_job_token() -> tuple[str, str, str]:
    """(token, hash, masked hint)."""
    token = JOB_TOKEN_PREFIX + secrets.token_urlsafe(24)
    return token, hash_token(token), mask(token)


def mask(token: str) -> str:
    return f"{token[:8]}…{token[-4:]}"


def job_token_allows(store, token: str | None, job: str) -> dict[str, Any] | None:
    """The token's record if it's an active job token that may run `job` (ANY_JOB: any active token), else None."""
    if not token or not token.startswith(JOB_TOKEN_PREFIX):
        return None
    rec = store.find_job_token(hash_token(token))
    if not rec or (job != ANY_JOB and rec.get("jobs") and job not in rec["jobs"]):
        return None
    return rec


def can_trigger(store, token: str | None, job: str) -> bool:
    """Admin token (when one is set) or a job token for this job. With the admin check off, a job token is still
    needed for the public /run links."""
    tok = admin_token()
    if token and tok and secrets.compare_digest(token, tok):
        return True
    return job_token_allows(store, token, job) is not None
