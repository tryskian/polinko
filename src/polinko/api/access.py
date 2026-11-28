"""Inbound API boundary; local-only by default, explicit token for remote use."""

import os
from pathlib import Path
from ipaddress import ip_address
from secrets import compare_digest
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from polinko.config import AppConfig


def access_error(request: Request, config: AppConfig) -> JSONResponse | None:
    try:
        host = urlsplit("//" + request.headers.get("host", "")).hostname
    except ValueError:
        host = None
    if host not in config.allowed_hosts:
        return JSONResponse({"detail": "Host is not allowed."}, status_code=403)

    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse(
            {"detail": "Cross-origin access is not allowed."}, status_code=403
        )

    if config.server_api_key is None:
        try:
            local = (
                request.client is not None
                and ip_address(request.client.host).is_loopback
            )
        except ValueError:
            local = False
        if not local:
            return JSONResponse(
                {"detail": "Remote access requires a server API key."}, status_code=403
            )
    elif request.url.path != "/health":
        provided = request.headers.get("authorization", "")
        expected = f"Bearer {config.server_api_key}"
        if not compare_digest(provided.encode(), expected.encode()):
            return JSONResponse(
                {"detail": "A valid server API key is required."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
    return None


def evidence_path(value: str, roots: tuple[Path, ...], base: Path) -> Path:
    """Resolve symlinks and constrain the file before any metadata or content read."""
    resolved = os.path.realpath(os.path.join(str(base), value))
    for root in roots:
        prefix = os.path.join(os.path.realpath(root), "")
        if resolved.startswith(prefix):
            return Path(resolved)
    raise HTTPException(
        status_code=403, detail="File path is outside approved evidence roots."
    )
