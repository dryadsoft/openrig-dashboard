"""Read the local Antigravity CLI version and Google's platform release manifest."""
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import urllib.request


# Platform manifest used by Google's https://antigravity.google/cli/install.sh
MANIFEST_BASE = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests"
INSTALL_GUIDE = "https://antigravity.google/docs/cli/getting-started/"
VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}")


def platform_tag():
    system = platform.system()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64",
            "amd64": "amd64"}.get(platform.machine().lower())
    if not arch:
        return None
    if system == "Darwin":
        return "darwin_" + arch
    if system == "Linux":
        libc, _ = platform.libc_ver()
        if libc == "glibc":
            return "linux_" + arch
        if libc == "musl" or Path("/lib/libc.musl-" + platform.machine() + ".so.1").is_file():
            return "linux_" + arch + "_musl"
    return None


def release_version():
    tag = platform_tag()
    if not tag:
        return None
    try:
        with urllib.request.urlopen(f"{MANIFEST_BASE}/{tag}.json", timeout=4) as reply:
            payload = reply.read(16385)
        if len(payload) <= 16384:
            manifest = json.loads(payload)
            value = manifest.get("version") if isinstance(manifest, dict) else None
            if isinstance(value, str) and VERSION.fullmatch(value):
                return value
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def status_lines():
    """Probe only on menu entry. Neither the updater nor an AGY session is started."""
    binary = shutil.which("agy")
    command = "agy"
    default = Path.home() / ".local/bin/agy"
    if not binary and default.is_file() and os.access(default, os.X_OK):
        binary = str(default)
        command = shlex.quote(binary)
    lines = []
    installed = None
    if binary:
        lines.append("설치 경로  " + binary)
        try:
            value = subprocess.check_output(
                [binary, "--version"], timeout=3, stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, text=True,
                env={**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}).strip()
            if VERSION.fullmatch(value):
                installed = value
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        lines.append("설치 버전  " + (installed or "미확인"))
    else:
        lines.extend(["AGY 실행 파일을 찾을 수 없습니다 (PATH · ~/.local/bin).",
                      "설치 안내  " + INSTALL_GUIDE])
    latest = release_version()
    lines.append("공식 배포 버전  " + (latest or "미확인"))
    if installed and latest:
        current = tuple(map(int, installed.split(".")))
        available = tuple(map(int, latest.split(".")))
        if current < available:
            lines.append(f"업데이트 가능  {installed} → {latest}")
        elif current == available:
            lines.append("공식 배포 버전과 동일합니다.")
        else:
            lines.append("설치 버전이 공식 배포 버전보다 높습니다.")
    if binary:
        lines.extend([f"공식 수동 업데이트 명령  {command} update",
                      "이전 버전 복원과 좌석 대화 재개를 검증할 때까지 자동 적용을 보류합니다."])
    return lines
