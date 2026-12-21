"""Read Codex's local hook inventory without changing configuration."""
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import time

try:
    import tomllib
except ImportError:  # System Python on macOS 12 and later may still be 3.9.
    tomllib = None


_TIMEOUT = 4
_MAX_REPLY = 4 * 1024 * 1024
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_KEY = re.compile(r'[A-Za-z0-9_-]+|"(?:[^"\\]|\\.)*"')


class _Cancelled(Exception):
    pass


def _env():
    return {
        key: value for key, value in os.environ.items()
        if not key.startswith("OPENRIG_")
        and not (key.startswith("CODEX_") and ("SESSION" in key or "THREAD" in key))
    }


def _inventory(binary, lead, on_wait):
    requests = [
        {"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "openrig-dashboard", "version": "1"},
            "capabilities": {"experimentalApi": True}}},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(lead)]}},
    ]
    with subprocess.Popen([binary, "app-server", "--listen", "stdio://"],
                          cwd=lead, env=_env(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            deadline = time.monotonic() + _TIMEOUT
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                buffer = bytearray()

                def send(request):
                    proc.stdin.write(json.dumps(request).encode() + b"\n")
                    proc.stdin.flush()

                def receive(request_id):
                    total = 0
                    while time.monotonic() < deadline:
                        if on_wait is not None:
                            try:
                                on_wait()
                            except Exception as exc:
                                raise _Cancelled() from exc
                        if not selector.select(min(0.1, max(0, deadline - time.monotonic()))):
                            continue
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        total += len(chunk)
                        if not chunk or total > _MAX_REPLY:
                            break
                        buffer.extend(chunk)
                        while b"\n" in buffer:
                            line, _, rest = buffer.partition(b"\n")
                            buffer[:] = rest
                            reply = json.loads(line)
                            if reply.get("id") == request_id:
                                return reply["result"]
                    raise ValueError("Codex hook inventory unavailable")

                send(requests[0])
                receive(1)
                send(requests[1])
                send(requests[2])
                return receive(2)
        finally:
            if proc.poll() is None:
                proc.kill()


def _keys(value):
    """Accept only bare and JSON-compatible double-quoted TOML keys."""
    parts = []
    while value:
        match = _KEY.match(value)
        if match is None:
            raise ValueError("Unsupported TOML key")
        token = match.group()
        parts.append(json.loads(token) if token.startswith('"') else token)
        value = value[match.end():].lstrip()
        if not value:
            return tuple(parts)
        if not value.startswith("."):
            break
        value = value[1:].lstrip()
    raise ValueError("Unsupported TOML key")


def _fallback_toml(content):
    """Read the simple TOML written by Codex; reject unsupported syntax."""
    tables = {}
    section = ()
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            match = re.fullmatch(r"\[(.+)\]\s*(?:#.*)?", line)
            if match is None:
                raise ValueError("Unsupported TOML section")
            section = _keys(match.group(1).strip())
            if section in tables:
                raise ValueError("Duplicate TOML section")
            tables[section] = {}
            continue
        match = re.match(r'((?:[^="]|"(?:[^"\\]|\\.)*")+)=(.*)', line)
        if match is None:
            raise ValueError("Unsupported TOML assignment")
        key = _keys(match.group(1).strip())
        raw = match.group(2).strip()
        value, end = json.JSONDecoder().raw_decode(raw)
        remainder = raw[end:].strip()
        if remainder and not remainder.startswith("#"):
            raise ValueError("Unsupported TOML value")
        if value is None:
            raise ValueError("Unsupported TOML value")
        if key in tables.setdefault(section, {}):
            raise ValueError("Duplicate TOML key")
        tables[section][key] = value

    result = {}
    for section, values in tables.items():
        table = result
        for part in section:
            table = table.setdefault(part, {})
            if not isinstance(table, dict):
                raise ValueError("Conflicting TOML section")
        for key, value in values.items():
            parent = table
            for part in key[:-1]:
                parent = parent.setdefault(part, {})
                if not isinstance(parent, dict):
                    raise ValueError("Conflicting TOML key")
            if key[-1] in parent:
                raise ValueError("Duplicate TOML key")
            parent[key[-1]] = value
    return result


def _profile_config(profile):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", profile):
        raise ValueError("Invalid Codex profile")
    root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
    path = root / (profile + ".config.toml")
    if path.is_symlink() or path.resolve().parent != root:
        raise ValueError("Invalid Codex profile path")
    content = path.read_text(encoding="utf-8")
    return tomllib.loads(content) if tomllib else _fallback_toml(content)


def _profile_status(profile, row):
    config = _profile_config(profile)
    features = config.get("features", {})
    hooks = config.get("hooks", {})
    state = hooks.get("state", {}).get(row["key"], {})
    for flag in (features.get("hooks", True), hooks.get("enabled", True),
                 state.get("enabled", True)):
        if not isinstance(flag, bool):
            return "unknown"
        if not flag:
            return "disabled"
    trusted_hash = state.get("trusted_hash")
    if trusted_hash is not None and (not isinstance(trusted_hash, str)
                                     or not _HASH.fullmatch(trusted_hash)):
        return "unknown"
    return "trusted" if trusted_hash == row["currentHash"] else "pending"


def status(binary, lead: Path, profile: str, group: int, handler: int, on_wait=None) -> str:
    """Return trusted, pending, disabled, unknown or unavailable.

    Missing exact inventory rows are unavailable. Errors and ambiguous rows are
    unknown. Named profiles are checked against their own stored trust hash.
    """
    try:
        lead = lead.resolve()
        source = str(lead / ".codex/hooks.json")
        key = f"{source}:user_prompt_submit:{group}:{handler}"
        result = _inventory(binary, lead, on_wait)
        data = result["data"]
        if len(data) != 1 or data[0]["cwd"] != str(lead) or data[0]["errors"]:
            return "unknown"
        rows = [row for row in data[0]["hooks"] if row["key"] == key]
        if not rows:
            return "unavailable"
        if len(rows) != 1:
            return "unknown"
        row = rows[0]
        if row["sourcePath"] != source or row["eventName"] != "userPromptSubmit":
            return "unknown"
        if not isinstance(row["enabled"], bool) or not _HASH.fullmatch(row["currentHash"]):
            return "unknown"
        if profile not in ("", "default", None):
            return _profile_status(profile, row)
        if not row["enabled"]:
            return "disabled"
        return {"trusted": "trusted", "untrusted": "pending",
                "changed": "pending", "modified": "pending"}.get(row["trustStatus"], "unknown")
    except _Cancelled as exc:
        raise exc.__cause__
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return "unknown"
