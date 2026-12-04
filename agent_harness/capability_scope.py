"""Bind saved deployment evidence to this installation and its current authenticated route."""
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile

from .errors import HarnessError


def _installation_key(directory, create):
    path = directory / "capability-scope.key"
    try:
        return path.read_bytes()
    except FileNotFoundError:
        if not create:
            return None

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish a fully written, private key exactly once, including concurrent first saves.
    fd, name = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(secrets.token_bytes(32))
        try:
            if os.name == "nt":
                os.rename(name, path)  # Windows rename fails if the destination exists.
            else:
                os.link(name, path)
        except FileExistsError:
            pass
    finally:
        Path(name).unlink(missing_ok=True)
    return path.read_bytes()


def scope_binding(config, directory, *, create=False):
    route = [config.url(), config.model, config.trust_env, config.secret()]
    try:
        key = _installation_key(directory, create)
    except OSError as exc:
        if create:
            raise HarnessError("capability_binding_unavailable",
                               "Unable to save the installation key for this connection check.", "configuration") from exc
        return None
    if not key or len(key) != 32:
        if create:
            raise HarnessError("capability_binding_unavailable",
                               "The installation key for connection checks is invalid.", "configuration")
        return None
    payload = json.dumps(route, separators=(",", ":")).encode("utf-8")
    return "v1." + hmac.digest(key, payload, "sha256").hex()
