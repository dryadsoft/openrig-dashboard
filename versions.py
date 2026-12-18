"""Stage and select verified Codex packages for OpenRig."""
import argparse
import base64
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

ROOT = Path.home() / ".local/share/openrig-codex"
CASK = Path("/opt/homebrew/Caskroom/codex")
BREW_BIN = Path("/opt/homebrew/bin/codex")
CACHE = Path.home() / ".codex/packages/app-server-daemon/releases"
TARGET = {
    ("Linux", "x86_64"): "x86_64-unknown-linux-musl",
    ("Darwin", "arm64"): "aarch64-apple-darwin",
    ("Darwin", "x86_64"): "x86_64-apple-darwin",
}.get((platform.system(), platform.machine()))
if TARGET == "x86_64-apple-darwin":
    CASK = Path("/usr/local/Caskroom/codex")
    BREW_BIN = Path("/usr/local/bin/codex")
LINUX = "x86_64-unknown-linux-musl"
REGISTRY = "https://registry.npmjs.org/@openai"
WRAPPER = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import re
import sys

def resume_args(args, active):
    # 0.178.0 rejects --add-dir on resume, even for existing directories.
    if (active != "0.178.0" or not os.environ.get("OPENRIG_SESSION_NAME")
            or "resume" not in args or "--add-dir" not in args or "--" in args):
        return args
    index = args.index("resume")
    if (index+1 >= len(args) or not re.fullmatch(
            r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", args[index+1])
            or any(a.startswith(("--sandbox=", "--add-dir=")) for a in args)
            or "--add-dir" in args[:index]):
        return args
    modes = [args[i+1] for i in range(index) if args[i] in ("-s", "--sandbox")]
    if len(modes) != args.count("-s") + args.count("--sandbox"):
        return args
    key = "sandbox_workspace_write.writable_roots="
    configs = [a for a in args if a.startswith(key)]
    profile = any(args[i:i+2] == ["-p","openrig-auto"] for i in range(index))
    workspace = modes == ["workspace-write"] or (not modes and profile)
    if workspace:
        # Preserve the launcher's original policy. Only translate OpenRig's
        # empty envelope or the known workspace profile, never custom roots.
        if configs != [key+"[]"] and not (profile and not configs and not modes):
            return args
        if not modes:
            home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
            try:
                lines = (home/"openrig-auto.config.toml").read_text().splitlines()
            except OSError:
                return args
            if ('sandbox_mode = "workspace-write"' not in lines
                    or any("writable_roots" in line for line in lines)):
                return args
    elif modes != ["danger-full-access"]:
        return args
    roots = []
    result = args[:index+2]
    i = index+2
    while i < len(args):
        if args[i] == "--add-dir":
            if i+1 >= len(args) or not os.path.isabs(args[i+1]):
                return args
            roots.append(args[i+1])
            i += 2
        else:
            result.append(args[i])
            i += 1
    if workspace:
        setting = key + json.dumps(roots,ensure_ascii=False)
        if configs:
            result[result.index(configs[0])] = setting
        else:
            result[index:index] = ["-c",setting]
    return result


root = Path(__file__).resolve().parents[1]
try:
    state = json.loads((root / "state.json").read_text())
    active = state["active"]
    if not isinstance(active, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", active):
        raise ValueError("no active version")
    binary = str(root / "releases" / active / "bin/codex")
    original = sys.argv[1:]
    args = resume_args(original, active)
    try:
        os.execv(binary, [binary] + args)
    except OSError:
        # exec failed before Codex started. Never retry a possibly live session.
        if args == original or state.get("previous") != "0.177.4":
            raise
        fallback = str(root / "releases" / "0.177.4" / "bin/codex")
        print("OpenRig Codex: launch failed, resuming with 0.177.4", file=sys.stderr)
        os.execv(fallback, [fallback] + original)
except (OSError, ValueError, KeyError) as error:
    sys.exit("OpenRig Codex: " + str(error))
'''

RESUME_FIX = ('0.178.0','0.179.0')


def launcher_for(release):
    # Keep the exact previously qualified launcher for older releases.
    if release!='0.179.0':
        return WRAPPER
    return WRAPPER.replace('active != "0.178.0"', 'active not in ("0.178.0", "0.179.0")')


REQUIREMENT = 'anchor apple generic and certificate leaf[subject.OU] = "2DC432GLL2"'


def version(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError(f"Invalid version: {value}")
    return value


def source_for(requested):
    if not TARGET:
        raise ValueError("Unsupported Codex platform")
    if TARGET == LINUX:
        if requested:
            return version(requested), None
        npm = Path(subprocess.check_output(["npm", "root", "-g"], text=True).strip())
        package = npm / "@openai/codex"
        metadata = json.loads((package / "package.json").read_text())
        if metadata.get("name") != "@openai/codex":
            raise ValueError("Unexpected npm package")
        return version(metadata["version"]), package
    if not requested:
        candidate = BREW_BIN.resolve(strict=True).parents[1]
        if candidate.parent != CASK:
            raise ValueError("Homebrew Codex does not resolve into the expected Caskroom")
        requested = candidate.name
    requested = version(requested)
    # Homebrew selects the version. Its copied helpers can prompt for
    # interactive approval on first use, long after a headless seat starts.
    # Prefer the matching native package, subject to the same signature checks.
    for directory in (CACHE / f"{requested}-{TARGET}", CASK / requested):
        if (directory / "codex-package.json").is_file():
            return requested, directory
    raise ValueError(f"No installed or cached package for {requested}")


def digest(stream, algorithm):
    result = hashlib.new(algorithm)
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(chunk)
    return result


def inventory(directory):
    hashes = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_file():
            with path.open("rb") as handle:
                hashes[str(path.relative_to(directory))] = digest(handle, "sha256").hexdigest()
    return hashes


def linux_package(directory, requested):
    tagged = requested + "-linux-x64"
    archive_url = f"{REGISTRY}/codex/-/codex-{tagged}.tgz"
    with urllib.request.urlopen(f"{REGISTRY}%2fcodex/{tagged}", timeout=30) as response:
        metadata = json.load(response)
    dist = metadata.get("dist", {})
    integrity = dist.get("integrity", "")
    if (metadata.get("name") != "@openai/codex" or metadata.get("version") != tagged
            or dist.get("tarball") != archive_url or not integrity.startswith("sha512-")):
        raise ValueError("Unexpected npm package metadata")
    expected = base64.b64decode(integrity[7:], validate=True)
    prefix = f"package/vendor/{LINUX}/"
    directory.mkdir()
    with tempfile.TemporaryFile(dir=directory.parent) as archive:
        with urllib.request.urlopen(archive_url, timeout=120) as response:
            shutil.copyfileobj(response, archive)
        archive.seek(0)
        if digest(archive, "sha512").digest() != expected:
            raise ValueError("npm archive integrity mismatch")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:gz") as tar:
            for member in tar:
                if not member.name.startswith(prefix):
                    continue
                relative = Path(member.name[len(prefix):])
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("Invalid npm archive path")
                path = directory / relative
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise ValueError("Unexpected npm archive member")
                path.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as payload, path.open("xb") as handle:
                    shutil.copyfileobj(payload, handle)
                path.chmod(0o755 if member.mode & 0o111 else 0o644)
    return inventory(directory)


def probe(executable, flag):
    try:
        return subprocess.check_output(
            [str(executable), flag], stdin=subprocess.DEVNULL,
            stderr=subprocess.STDOUT, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(
            f"{executable.name} 실행 확인 실패 · 실행 권한 및 설치 상태 확인 필요 ({error})"
        ) from error


def verify(directory, requested):
    metadata = json.loads((directory / "codex-package.json").read_text())
    expected = dict(version=requested, layoutVersion=1, target=TARGET, variant="codex",
                    entrypoint="bin/codex",
                    pathDir="codex-path", resourcesDir="codex-resources")
    if any(metadata.get(k) != v for k, v in expected.items()):
        raise ValueError("Unexpected Codex package layout or version")
    required = ["bin/codex", "bin/codex-code-mode-host", "codex-path/rg"]
    if "execServer" in metadata:
        if metadata["execServer"] != "bin/codex-exec-server":
            raise ValueError("Unexpected exec-server path")
        required.append(metadata["execServer"])
    if not all(os.access(directory / name, os.X_OK) for name in required):
        raise ValueError("Incomplete Codex package")
    for path in directory.rglob("*"):
        if path.is_symlink():
            if path == directory / "codex" and os.readlink(path) == "bin/codex":
                continue
            raise ValueError(f"Unexpected symlink: {path}")
        if TARGET != LINUX and path.is_file() and (
            path.parent.name in {"bin", "codex-path"} or path.suffix == ".dylib"
        ):
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R", "=" + REQUIREMENT,
                            str(path)], check=True)
    reported = probe(directory / "bin/codex", "--version")
    for name in required[1:]:
        probe(directory / name, "--version" if name == "codex-path/rg" else "--help")
    if reported.strip() != f"codex-cli {requested}":
        raise ValueError(f"Unexpected version output: {reported.strip()}")


def atomic_write(path, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content.encode())
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def lock(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def status(root):
    state = root / "state.json"
    data = json.loads(state.read_text()) if state.exists() else {"active": None, "previous": None}
    releases = root / "releases"
    data["staged"] = sorted(p.name for p in releases.glob("[0-9]*") if p.is_dir())
    return data


def _write_launcher(root, release):
    path = root / "bin/codex"
    if path.is_symlink() or not path.is_file():
        raise ValueError("전용 실행기 경로 확인 필요")
    current = path.read_bytes()
    desired = launcher_for(release)
    if current == desired.encode():
        return
    if current not in {launcher_for(v).encode() for v in RESUME_FIX} and hashlib.sha256(current).hexdigest() not in {
            "e6755fac03408883df4f883b43fca85a45701dbc38c4cbca0989591bc822e0e8",
            "5a0741afc1a9a40facee833873da8c56e5f74c937968296e178c22914d1cc95d"}:
        raise ValueError("사용자 지정 실행기 유지 · 호환성 확인 필요")
    atomic_write(path, desired, 0o755)


def refresh_launcher(root):
    with lock(root):
        _write_launcher(root,status(root)['active'])


def stage(root, requested, launcher=True):
    source = None
    if requested:
        requested = version(requested)
    else:
        requested, source = source_for(None)
    with lock(root):
        releases = root / "releases"
        releases.mkdir(exist_ok=True)
        destination = releases / requested
        if destination.exists():
            verify_staged(root, requested)
        else:
            with tempfile.TemporaryDirectory(dir=releases) as work:
                package = Path(work) / "package"
                if TARGET == LINUX:
                    hashes = linux_package(package, requested)
                else:
                    if source is None:
                        _, source = source_for(requested)
                    shutil.copytree(source, package, symlinks=True)
                verify(package, requested)
                if TARGET == LINUX:
                    receipts = root / "receipts"
                    receipts.mkdir(exist_ok=True)
                    atomic_write(receipts / f"{requested}.json", json.dumps(hashes), 0o600)
                os.rename(package, destination)
        if not launcher:
            return
        bindir = root / "bin"
        bindir.mkdir(exist_ok=True)
        if (bindir/'codex').exists() or (bindir/'codex').is_symlink():
            _write_launcher(root,status(root)['active'])
        else:
            atomic_write(bindir / "codex", launcher_for(status(root)['active']), 0o755)


def verify_staged(root, requested):
    package = root / "releases" / requested
    if TARGET == LINUX:
        receipt = root / "receipts" / f"{requested}.json"
        if json.loads(receipt.read_text()) != inventory(package):
            raise ValueError("Staged package integrity mismatch")
    verify(package, requested)


def switch(root, requested=None, expected=None):
    with lock(root):
        state = status(root)
        if expected is not None and state['active'] != expected:
            raise ValueError('Codex 전환 중 활성 버전 변경')
        target = version(requested) if requested else state["previous"]
        if not target or target not in state["staged"]:
            raise ValueError("Requested release has not been staged")
        verify_staged(root, target)
        if target != state["active"]:
            if root == ROOT:
                import runtime_compat
                runtime_compat.guard_switch(target)
            updated = {"active": target, "previous": state["active"]}
            change = target=='0.179.0' or state['active']=='0.179.0'
            if change:
                _write_launcher(root,target)
            try:
                atomic_write(root / "state.json", json.dumps(updated) + "\n", 0o600)
            except Exception:
                if change:
                    _write_launcher(root,state['active'])
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("stage").add_argument("version", nargs="?")
    actions.add_parser("activate").add_argument("version")
    for name in ("rollback", "path", "status"):
        actions.add_parser(name)
    args = parser.parse_args()
    if args.action == "stage":
        import runtime_compat
        stage(ROOT, args.version, launcher=not runtime_compat.managed())
    elif args.action == "activate":
        switch(ROOT, args.version)
    elif args.action == "rollback":
        switch(ROOT)
    data = status(ROOT)
    if args.action == "path":
        if not data["active"]:
            raise ValueError("No active OpenRig Codex release")
        entry = ROOT / "releases" / version(data["active"]) / "bin/codex"
        if not entry.is_file():
            raise ValueError(f"Missing active executable: {entry}")
        print(entry)
    else:
        print(json.dumps(data))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
