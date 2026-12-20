"""Check, update, and roll back a standalone Antigravity CLI installation."""
import contextlib
from dataclasses import dataclass
import fcntl
import hashlib
import http.client
import json
import mmap
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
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
            installed = embedded_version(active_binary())
        except (OSError, ValueError):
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
                      "업데이트·롤백은 대상 버전을 확인한 뒤 실행하세요."])
    return lines


class NoPrevious(ValueError):
    """A rollback needs an explicit version because no local backup was found."""


@dataclass(frozen=True)
class Package:
    version: str
    url: str
    algorithm: str
    checksum: str


@dataclass(frozen=True)
class Plan:
    action: str
    current: str
    digest: str
    target: str
    package: Package
    source: str
    previous_digest: str
    explicit: bool

    @property
    def lines(self):
        result = [f"AGY {self.current} → {self.target}", self.source,
                  "현재 실행 파일을 백업하고 공식 배포본을 검증한 뒤 교체합니다."]
        if self.action == "rollback":
            result.extend(["다음 AGY 실행에서 자체 업데이트될 수 있습니다.",
                           "버전을 유지하려면 AGY 실행 환경에 AGY_CLI_DISABLE_AUTO_UPDATE=true를 설정하세요."])
        return result


def require(value, message):
    if not value:
        raise ValueError(message)


def metadata(url):
    with urllib.request.urlopen(url, timeout=10) as reply:
        data = reply.read(262145)
    require(len(data) <= 262144, "AGY 배포 메타데이터 크기 초과")
    value = json.loads(data)
    require(isinstance(value, dict), "AGY 배포 메타데이터 형식 오류")
    return value


def official(tag, version=None):
    if version is None:
        data = metadata(f"{MANIFEST_BASE}/{tag}.json")
        v, url, digest = (data.get(k) for k in ("version", "url", "sha512"))
        require(isinstance(v, str) and VERSION.fullmatch(v) and isinstance(url, str)
                and re.fullmatch(r"https://storage\.googleapis\.com/antigravity-public/antigravity-cli/"
                                 + re.escape(v) + r"-[0-9]+/[\w-]+/[\w.-]+\.tar\.gz", url)
                and isinstance(digest, str) and re.fullmatch("[a-f0-9]{128}", digest),
                "공식 AGY 매니페스트 확인 실패")
        return Package(v, url, "sha512", digest)
    require(isinstance(version, str) and VERSION.fullmatch(version), "버전은 x.y.z 숫자 형식입니다")
    repo = "google-antigravity/antigravity-cli"
    data = metadata(f"https://api.github.com/repos/{repo}/releases/tags/{version}")
    require(data.get("tag_name") == version and data.get("draft") is False
            and data.get("prerelease") is False, "AGY 공식 안정 버전 미확인")
    platform_name = tag.replace("darwin_", "mac_").replace("_amd64", "_x64")
    name = f"agy_cli_{platform_name}.tar.gz"
    url = f"https://github.com/{repo}/releases/download/{version}/{name}"
    assets = [a for a in data.get("assets", []) if isinstance(a, dict) and a.get("name") == name
              and a.get("browser_download_url") == url]
    require(len(assets) == 1 and isinstance(assets[0].get("digest"), str)
            and re.fullmatch("sha256:[0-9a-f]{64}", assets[0]["digest"]), "AGY 공식 파일 해시 미확인")
    return Package(version, url, "sha256", assets[0]["digest"][7:])


def store():
    return Path.home() / ".local/share/openrig-agy"


def directory(path, create=False):
    home = Path.home()
    # Group-writable descendants are private behind an owner-only ancestor
    # (e.g. ~/.local mode 0700 on Ubuntu). Never traverse a symlink.
    private = False
    steps = [home]
    for name in path.relative_to(home).parts:
        steps.append(steps[-1] / name)
    for step in steps:
        if create and not step.exists():
            step.mkdir(mode=0o700)
        info = step.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and
                (private or not info.st_mode & 0o022), "AGY 디렉터리 소유권·권한 미확인")
        private = private or not info.st_mode & 0o077


def regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and not info.st_mode & (0o022 | stat.S_ISUID | stat.S_ISGID), "AGY 파일 소유권·권한 미확인")


def digest_file(path):
    with path.open("rb") as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def embedded_version(path):
    # Read the compiled-in release line without executing an unverified .old.
    # Refuse ambiguous/new formats. Official archive bytes are checked at apply.
    regular(path)
    require(path.stat().st_size <= 768 * 1024**2, "AGY 실행 파일 크기 초과")
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        require(data[:4] in (b"\x7fELF", b"\xcf\xfa\xed\xfe"), "AGY 독립 실행 파일 미확인")
        versions = set(re.findall(rb"\x00([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})\n\x00", data))
    require(len(versions) == 1, "AGY 바이너리 버전 식별 실패")
    return versions.pop().decode("ascii")


def active_binary():
    path = Path.home() / ".local/bin/agy"
    selected = shutil.which("agy")
    require(not selected or Path(selected) == path, "지원 대상은 ~/.local/bin/agy 독립 설치본입니다")
    directory(path.parent)
    regular(path)
    require(os.access(path, os.X_OK), "AGY 실행 권한 미확인")
    return path


def quiescent():
    import localrig
    import recovery
    import runtime_agy

    listing = subprocess.check_output(["ps", "-axo", "comm="], text=True, timeout=6)
    require(listing.strip(), "AGY 프로세스 조회 실패")
    for line in listing.splitlines():
        name = Path(line.strip().removesuffix(" (deleted)")).name
        require(not re.fullmatch(r"(?:agy(?:\.\d+\.old)?|antigravity)", name), "실행 중인 AGY 프로세스가 있습니다")
    localrig.local_only()
    for row in recovery.roster(None, all_local=True).values():
        if row.get("runtime") not in runtime_agy.RUNTIMES:
            continue
        require(row.get("sessionStatus") == "exited" and row.get("intentionallyStopped") is True
                and row.get("needsAttention") is False and not row.get("heldReason")
                and not row.get("arbitratedNeedsInput") and "terminalActive" in row
                and (row["terminalActive"] is False or row["terminalActive"] is None)
                and row.get("hasAssignedWork") is False and all(row.get(k) == 0 for k in (
                    "assignedWorkCount", "pendingWorkCount", "inProgressWorkCount", "blockedWorkCount")),
                "실행·작업 중이거나 상태가 불확실한 AGY 좌석이 있습니다")
        name = row["canonicalSessionName"]
        require(not any(name in (q.get("sourceSession"), q.get("destinationSession"),
                                 q.get("returnRoute"), q.get("handedOffTo")) for q in localrig.queue()),
                "AGY 좌석에 연결된 큐 작업이 있습니다")
        runtime_agy.proof(row, "saved", recovery.idle_bridge())


def prior(path, digest):
    receipt = store() / ("previous-" + digest)
    if store().exists():
        directory(store())
    if receipt.exists() or receipt.is_symlink():
        regular(receipt)
        require(receipt.stat().st_size == 64, "AGY 백업 기록 손상")
        old_hash = receipt.read_text("ascii")
        require(re.fullmatch("[0-9a-f]{64}", old_hash), "AGY 백업 기록 손상")
        old = store() / old_hash
        regular(old)
        require(digest_file(old) == old_hash, "AGY 백업 무결성 검증 실패")
        return old, "대시보드가 저장한 이전 설치본", old_hash
    old_files = sorted((p for p in path.parent.glob("agy.*.old")
                        if re.fullmatch(r"agy\.[0-9]{19}\.old", p.name)), reverse=True)
    if not old_files:
        raise NoPrevious("이전 설치 기록 없음 · 복원할 공식 버전을 지정하세요")
    old = old_files[0]
    regular(old)
    return old, "AGY가 남긴 이전 설치본", digest_file(old)


def prepare(action, version=None):
    require(action in ("update", "rollback"), "알 수 없는 AGY 버전 작업")
    require(version is None or action == "rollback", "업데이트 대상은 최신 공식 버전입니다")
    tag = platform_tag()
    require(tag, "지원되지 않는 AGY 플랫폼")
    path = active_binary()
    current = embedded_version(path)
    digest = digest_file(path)
    old_hash = ""
    if action == "rollback" and version is None:
        old, source, old_hash = prior(path, digest)
        v = embedded_version(old)
    else:
        v = version
        source = "직접 지정한 공식 이전 버전" if version is not None else "플랫폼 공식 최신 배포본"
    installed = tuple(map(int, current.split(".")))
    if old_hash and tuple(map(int, v.split("."))) >= installed:
        raise NoPrevious("복원할 더 낮은 이전 설치 버전 없음 · 공식 버전을 지정하세요")
    pkg = official(tag, v)
    target = tuple(map(int, pkg.version.split(".")))
    require(target < installed if action == "rollback" else target > installed,
            "현재 버전보다 낮은 공식 버전을 지정하세요" if action == "rollback" else "적용할 새 AGY 버전이 없습니다")
    quiescent()
    return Plan(action, current, digest, pkg.version, pkg, source, old_hash, version is not None)


LIMIT = 768 * 1024**2


def stage(pkg, work):
    archive = work / "package.tgz"
    binary = work / "agy"
    digest = hashlib.new(pkg.algorithm)
    with urllib.request.urlopen(pkg.url, timeout=30) as reply, archive.open("xb") as output:
        for chunk in iter(lambda: reply.read(1024 * 1024), b""):
            require(output.tell() + len(chunk) <= LIMIT, "AGY 압축 파일 크기 초과")
            output.write(chunk)
            digest.update(chunk)
    require(digest.hexdigest() == pkg.checksum, "AGY 공식 파일 체크섬 불일치")
    # Google's flat archives have exactly one regular file named antigravity.
    with tarfile.open(archive, "r|gz") as bundle:
        member = bundle.next()
        require(member and member.name == "antigravity" and member.isreg()
                and 0 < member.size <= LIMIT, "AGY 배포 파일 구조 오류")
        with bundle.extractfile(member) as stream, binary.open("xb") as output:
            shutil.copyfileobj(stream, output, 1024 * 1024)
        require(binary.stat().st_size == member.size and bundle.next() is None, "AGY 배포 파일 구조 오류")
    binary.chmod(0o700)
    require(embedded_version(binary) == pkg.version, "AGY 배포 파일 버전 불일치")
    return binary


def atomic_copy(source, destination, mode):
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        tmp = Path(output.name)
    try:
        shutil.copyfile(source, tmp)
        tmp.chmod(mode)
        with tmp.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)


def probe(path):
    return subprocess.check_output([str(path), "--version"], timeout=6, stdin=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, text=True,
                                   env={**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}).strip()


@contextlib.contextmanager
def exclusive(path):
    directory(path.parent, create=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb+") as lock:
        info = os.fstat(lock.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1,
                "AGY 잠금 파일 소유권·형식 미확인")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("AGY 업데이트 또는 자동 호출 관리자가 실행 중입니다") from exc
        yield


def apply(plan):
    """Apply exactly the confirmed plan; re-read live state before the swap."""
    path = active_binary()
    root = store()
    directory(root, create=True)
    require(not root.stat().st_mode & 0o077, "AGY 백업 폴더는 소유자 전용이어야 합니다")
    with exclusive(root / "lock"), tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        fresh = prepare(plan.action, plan.target if plan.explicit else None)
        require(fresh == plan, "확인 후 AGY 계획 변경 · 다시 조회하세요")
        try:
            staged = stage(fresh.package, work)
        except (tarfile.TarError, EOFError) as exc:
            raise ValueError("AGY 배포 압축 파일을 읽을 수 없습니다") from exc
        target_hash = digest_file(staged)
        require(not fresh.previous_digest or fresh.previous_digest == target_hash,
                "이전 설치본이 해당 공식 릴리스와 일치하지 않습니다")
        require(probe(staged) == fresh.target, "AGY 교체 전 실행 검사 실패")
        with contextlib.ExitStack() as locks:
            for lock in (Path.home() / ".local/state/rig-idle/lock",
                         Path.home() / ".local/share/openrig/on-demand/manager.lock"):
                if lock.exists() or lock.is_symlink():
                    locks.enter_context(exclusive(lock))
            locks.enter_context(exclusive(Path.home() / ".gemini/antigravity-cli/updater/update.lock"))
            backup = root / fresh.digest
            require(active_binary() == path and digest_file(path) == fresh.digest, "AGY 설치본 변경")
            mode = stat.S_IMODE(path.stat().st_mode)
            atomic_copy(path, backup, 0o700)
            require(digest_file(backup) == fresh.digest, "AGY 설치본 백업 실패")
            quiescent()
            marker = work / "previous"
            marker.write_text(fresh.digest, encoding="ascii")
            atomic_copy(marker, root / ("previous-" + target_hash), 0o600)
            require(active_binary() == path and digest_file(path) == fresh.digest, "AGY 교체 직전 설치본 변경")
            atomic_copy(staged, path, mode)
            try:
                require(digest_file(path) == target_hash and probe(path) == fresh.target,
                        "AGY 적용 후 실행 검사 실패")
            except BaseException:
                atomic_copy(backup, path, mode)
                require(digest_file(path) == fresh.digest, "AGY 기존 실행 파일 복원 실패")
                raise
    result = [f"AGY {fresh.current} → {fresh.target} 적용 및 실행 확인", "기존 실행 파일 백업 완료"]
    if fresh.action == "rollback":
        result.append("AGY 실행 환경에서 자체 업데이트를 허용하면 다시 업데이트될 수 있습니다.")
    return result
