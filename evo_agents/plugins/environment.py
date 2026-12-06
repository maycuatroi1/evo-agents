"""Where the backend of an isolated plugin lives on the plugin host's machine, under which user, and the
trampoline and launcher it starts through (docs/plugins.md, Where a backend runs)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from evo_agents.plugins.bundle import read_bundle
from evo_agents.plugins.protocol import PROTOCOL
from evo_agents.plugins.requirements import WHEELS, RequirementsError, normalized, parse_requirements

UID_BASE = 200_000
PR_SET_DUMPABLE = 4
NOT_DUMPABLE_EXIT = 70
READY = ".evo-ready"
REQUIREMENTS_COPY = ".evo-requirements.txt"
INSTALL_TIMEOUT = 600
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"
LIMITS = {"core": 0, "nofile": 1024, "as": 4 * 1024**3}  # no core file: it would hold the plugin's secrets
NPROC = 128  # RLIMIT_NPROC counts by real user
SAME_USER = "-"
KEEP_ROOT = "root"
NO_USER_EXIT = 71
KILLER_UID_BASE = 100_000
MAX_PLUGIN_ID = UID_BASE - KILLER_UID_BASE
MAX_FDS = 1 << 20
CLOSE_FDS = (  # uvloop's subprocess_exec ignores close_fds
    "def close_fds():\n"
    "    try:\n"
    "        fds = [int(n) for n in os.listdir('/proc/self/fd' if os.path.isdir('/proc/self/fd') else '/dev/fd')]\n"
    "    except (OSError, ValueError):\n"
    "        try:\n"
    "            top = os.sysconf('SC_OPEN_MAX')\n"
    "        except (OSError, ValueError):\n"
    "            top = -1\n"
    f"        os.closerange(3, top if top > 3 else {MAX_FDS})\n"
    "        return\n"
    "    for fd in fds:\n"
    "        if fd > 2:\n"
    "            try:\n"
    "                os.close(fd)\n"
    "            except OSError:\n"
    "                pass\n"
)
TAKE_USER = (
    "def refuse(why):\n"
    "    sys.stderr.write('evo-agents plugin: ' + why + '\\n')\n"
    f"    sys.exit({NO_USER_EXIT})\n"
    "def held_caps():\n"
    "    if not sys.platform.startswith('linux'):\n"
    "        return []\n"
    "    with open('/proc/self/status') as status:\n"
    "        caps = [int(line.split()[1], 16) for line in status\n"
    "                if line.startswith(('CapPrm:', 'CapEff:', 'CapAmb:'))]\n"
    "    if len(caps) < 2:\n"
    "        raise ValueError('/proc/self/status shows no CapPrm and CapEff')\n"
    "    return caps\n"
    "def take_user(ruid, euid, suid, gid):\n"
    "    if min(ruid, euid, suid, gid) <= 0:\n"
    "        refuse('will not take user or group 0')\n"
    "    try:\n"
    "        os.setgroups([])\n"
    "        os.setresgid(gid, gid, gid)\n"
    "        os.setresuid(ruid, euid, suid)\n"
    "        held = (os.getresuid(), os.getresgid(), os.getgroups())\n"
    "        caps = held_caps()\n"
    "    except (OSError, ValueError, AttributeError) as exc:\n"
    "        refuse('cannot take user %d: %s' % (euid, exc))\n"
    "    if held != ((ruid, euid, suid), (gid, gid, gid), []) or any(caps):\n"
    "        refuse('does not hold exactly user %d and group %d with no capability' % (euid, gid))\n"
    "def keep_user():\n"
    "    try:\n"
    "        ids = os.getresuid() if hasattr(os, 'getresuid') else (os.getuid(), os.geteuid())\n"
    "        caps = held_caps()\n"
    "    except (OSError, ValueError) as exc:\n"
    "        refuse('cannot read the host user: %s' % exc)\n"
    "    if 0 in ids:\n"
    "        refuse('will not run a backend under the host user root')\n"
    "    if any(caps):\n"
    "        refuse('will not run a backend with a capability of the host user')\n"
)
TRAMPOLINE = (
    "import os, sys\n" + CLOSE_FDS + TAKE_USER + "close_fds()\n"
    "if sys.argv[1] == '-':\n"
    "    keep_user()\n"
    "elif sys.argv[1] != 'root':\n"
    "    try:\n"
    "        uid, gid = (int(part) for part in sys.argv[1].split(':'))\n"
    "    except ValueError:\n"
    "        refuse('no user:group in %r' % sys.argv[1])\n"
    "    take_user(uid, uid, uid, gid)\n"
    "os.chdir(os.environ['HOME'])\n"
    "if sys.platform.startswith('linux'):\n"
    "    import resource\n"
    "    for item in filter(None, sys.argv[2].split(',')):\n"
    "        name, _, value = item.partition('=')\n"
    "        which = getattr(resource, 'RLIMIT_' + name.upper())\n"
    "        hard = resource.getrlimit(which)[1]\n"
    "        limit = int(value) if hard == resource.RLIM_INFINITY else min(int(value), hard)\n"
    "        resource.setrlimit(which, (limit, limit))\n"
    "os.execv(sys.argv[3], sys.argv[3:])\n"
)
LAUNCHER = (
    "import ctypes, os, runpy, sys\n"
    "if sys.platform.startswith('linux'):\n"
    "    libc = ctypes.CDLL(None, use_errno=True)\n"
    "    if libc.prctl(4, 0, 0, 0, 0) != 0:\n"
    "        sys.stderr.write('evo-agents plugin launcher: cannot mark the process not dumpable\\n')\n"
    "        sys.exit(70)\n"
    "entry = os.path.abspath(sys.argv[1])\n"
    "sys.argv = sys.argv[1:]\n"
    "sys.path.insert(0, os.path.dirname(entry))\n"
    "runpy.run_path(entry, run_name='__main__')\n"
)


class PlacementError(RuntimeError):
    """A plugin that cannot be placed or started here: its bundle, its environment or its requirements."""


@dataclass(frozen=True)
class Placement:
    """The three directories of one version of one plugin, and the Python of its environment."""

    name: str
    version: str
    code: Path
    env: Path
    data: Path

    @property
    def python(self) -> Path:
        return self.env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


@dataclass(frozen=True)
class Identity:
    """The user and group a backend runs under, when the host can give it its own."""

    uid: int
    gid: int


def placement(root: Path, name: str, version: str) -> Placement:
    where = root / "code" / name / version, root / "envs" / name / version, root / "data" / name
    return Placement(name, version, *where)


def running_as_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def identity(plugin_id: int) -> Identity | None:
    """The user of the backend of plugin ``plugin_id``: its own as root, None (the host's) otherwise."""
    if not running_as_root():
        return None
    return Identity(UID_BASE + plugin_id, UID_BASE + plugin_id)


def killer_uid(owner: Identity) -> int | None:
    """The real user of the process that kills ``owner``'s processes (``process.kill_user``): one no process of the
    plugin has, so none of them may signal or trace it, while its effective user, the plugin's, lets it signal them
    all. None when ``owner`` is no user ``identity`` gives for a plugin id below MAX_PLUGIN_ID: from there on the
    killers' users would meet the backends', so the host starts no backend for such an id and the hub installs none."""
    index = owner.uid - UID_BASE
    return KILLER_UID_BASE + index if 0 <= index < MAX_PLUGIN_ID else None


def isolation() -> str:
    """``uid`` when each backend gets a user of its own, ``process`` when they share the host's."""
    return "uid" if running_as_root() else "process"


def set_not_dumpable() -> bool:
    """Mark this process not dumpable on Linux, as the launcher does each backend; False elsewhere or on failure."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _ready(directory: Path, stamp: str) -> bool:
    try:
        return (directory / READY).read_text(encoding="utf-8") == stamp
    except OSError:
        return False


def _write_ready(filled: Path, stamp: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(filled / READY, flags, 0o444)
    except FileExistsError:
        raise PlacementError(f"{filled.name} holds a {READY} the host did not write; it is not used") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as marker:
        marker.write(stamp)


def _replace(directory: Path, filled: Path, stamp: str) -> None:
    _write_ready(filled, stamp)
    if directory.exists():
        shutil.rmtree(directory)
    filled.rename(directory)


def _mkdirs(directory: Path) -> None:
    missing = []
    while not directory.exists():
        missing.append(directory)
        directory = directory.parent
    for path in reversed(missing):
        path.mkdir(exist_ok=True)
        path.chmod(0o755)


def _seal(directory: Path, owner: Identity | None) -> None:
    if owner is None:
        directory.chmod(0o755)
        return
    directory.chmod(0o750)
    os.chown(directory, -1, owner.gid, follow_symlinks=False)


def extract(data: bytes, code: Path, owner: Identity | None = None) -> str:
    """Write the files of bundle ``data`` into ``code``, read-only, unless it holds them already; the bundle's
    SHA-256. PlacementError for a bundle that is not one."""
    sha256 = hashlib.sha256(data).hexdigest()
    if not _ready(code, sha256):
        try:
            contents = read_bundle(data)
        except ValueError as exc:
            raise PlacementError(f"the bundle does not read: {exc}") from None
        _mkdirs(code.parent)
        filled = Path(tempfile.mkdtemp(prefix=".extract-", dir=code.parent))
        for entry in contents.files:
            target = filled / entry.path
            target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            target.write_bytes(entry.data)
            target.chmod(0o555 if entry.executable else 0o444)
        _replace(code, filled, sha256)
    _seal(code, owner)
    return sha256


def _install_env(where: Placement) -> dict[str, str]:
    kept = {name: os.environ[name] for name in ("PATH", "LANG", "SYSTEMROOT") if name in os.environ}
    home = {"HOME": str(where.data), "TMPDIR": str(where.data / "tmp")}
    return {**kept, **home, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def _run(command: list[str], doing: str, where: Placement, cwd: Path, owner: Identity | None = None) -> None:
    user = {} if owner is None else {"user": owner.uid, "group": owner.gid, "extra_groups": []}
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=INSTALL_TIMEOUT,
            env=_install_env(where),
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            check=False,
            **user,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PlacementError(f"cannot {doing}: {exc}") from None
    if done.returncode != 0:
        tail = " | ".join((done.stderr or done.stdout).strip().splitlines()[-3:])
        raise PlacementError(f"cannot {doing} (exit {done.returncode}): {tail[:600]}")


def _entries(tree: Path):
    yield tree
    for top, directories, files in os.walk(tree, followlinks=False):
        for name in (*directories, *files):
            yield Path(top) / name


def _give(tree: Path, owner: Identity) -> None:
    for path in reversed(list(_entries(tree))):
        if not path.is_symlink():
            os.chown(path, owner.uid, owner.gid, follow_symlinks=False)


def _take_back(tree: Path, owner: Identity) -> None:
    for path in _entries(tree):
        info = os.lstat(path)
        if info.st_uid != owner.uid:
            continue
        directory = stat.S_ISDIR(info.st_mode)
        if stat.S_ISLNK(info.st_mode) or (not directory and info.st_mode & (stat.S_ISUID | stat.S_ISGID)):
            path.unlink()
            continue
        os.chown(path, 0, 0, follow_symlinks=False)
        os.chmod(path, 0o755 if directory else stat.S_IMODE(info.st_mode) & 0o755)


def read_requirements(where: Placement, requirements: str) -> tuple[str, Path]:
    """The file pip may read, written from the plugin's ``requirements``, and the bundle's wheels directory next to
    it; PlacementError for a file the host refuses (``evo_agents.plugins.requirements``)."""
    wanted = where.code / requirements
    try:
        text = wanted.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise PlacementError(
            f"the manifest names requirements {requirements}, which the bundle does not hold"
        ) from None
    try:
        parsed = parse_requirements(text)
    except RequirementsError as exc:
        raise PlacementError(f"{requirements}: {exc}") from None
    wheels = wanted.parent / WHEELS
    if parsed and not wheels.is_dir():
        raise PlacementError(f"{requirements} names wheels, but the bundle has no {WHEELS}/ next to it")
    return normalized(parsed), wheels


def build_env(where: Placement, requirements: str | None, owner: Identity | None = None, python: str = sys.executable):
    """Make the plugin's virtual environment, its requirements installed from the bundle's wheels under ``owner``,
    unless it is made already. ``prepare_data`` runs first: pip's HOME and TMPDIR are the plugin's."""
    lines, wheels = read_requirements(where, requirements) if requirements else ("", None)
    stamp = hashlib.sha256(lines.encode()).hexdigest() if requirements else "-"
    if _ready(where.env, stamp):
        _seal(where.env, owner)
        return
    _mkdirs(where.env.parent)
    filled = Path(tempfile.mkdtemp(prefix=".venv-", dir=where.env.parent))
    empty = _empty_dir(where.env.parent)
    try:
        venv = [python, "-I", "-m", "venv", "--without-pip", "--clear", str(filled)]
        _run(venv, f"make the environment of plugin {where.name}", where, empty)
        if lines:
            _install(where, lines, wheels, filled, empty, owner, python)
    finally:
        empty.rmdir()
    _seal(filled, owner)
    _replace(where.env, filled, stamp)


def _empty_dir(parent: Path) -> Path:
    empty = Path(tempfile.mkdtemp(prefix=".cwd-", dir=parent))
    empty.chmod(0o555)
    return empty


def _install(where: Placement, lines: str, wheels, filled: Path, cwd: Path, owner: Identity | None, python: str):
    (filled / REQUIREMENTS_COPY).write_text(lines, encoding="utf-8")
    target = filled / where.python.relative_to(where.env)
    pip = [python, "-I", "-m", "pip", "--isolated", "--no-cache-dir", "--disable-pip-version-check", "--no-input"]
    pip += ["--python", str(target), "install", "--no-index", "--find-links", str(wheels), "--only-binary=:all:"]
    pip += ["--require-hashes", "-r", str(filled / REQUIREMENTS_COPY)]
    if owner is not None:
        _give(filled, owner)
    try:
        _run(pip, f"install the requirements of plugin {where.name}", where, cwd, owner)
    finally:
        if owner is not None:
            _take_back(filled, owner)


def _own_dir(directory: Path, owner: Identity) -> None:
    os.chown(directory, 0, 0, follow_symlinks=False)
    directory.chmod(0o700)


def prepare_data(where: Placement, owner: Identity | None) -> None:
    """The plugin's data directory and its tmp, mode 0700, owned by ``owner`` when it has a user of its own.

    As root without CAP_FOWNER, chmod works only on what root owns, and without CAP_DAC_OVERRIDE root cannot enter a
    directory of the backend's user: so the host takes the data directory back first, makes ``tmp`` a real directory
    (a link the backend left there is removed, never followed), sets the modes, then hands both to the backend."""
    data, tmp = where.data, where.data / "tmp"
    _mkdirs(data.parent)
    if owner is None:
        tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
        data.chmod(0o700)
        tmp.chmod(0o700)
        return
    data.mkdir(mode=0o700, exist_ok=True)
    _own_dir(data, owner)
    if tmp.is_symlink() or (tmp.exists() and not tmp.is_dir()):
        tmp.unlink()
    tmp.mkdir(mode=0o700, exist_ok=True)
    _own_dir(tmp, owner)
    for directory in (tmp, data):
        os.chown(directory, owner.uid, owner.gid, follow_symlinks=False)


def backend_env(where: Placement) -> dict[str, str]:
    """The whole environment of a backend, built from nothing."""
    return {
        "PATH": f"{where.python.parent}{os.pathsep}{SYSTEM_PATH}",
        "HOME": str(where.data),
        "TMPDIR": str(where.data / "tmp"),
        "LANG": "C.UTF-8",
        "VIRTUAL_ENV": str(where.env),
        "EVO_PLUGIN": where.name,
        "EVO_PLUGIN_VERSION": where.version,
        "EVO_PLUGIN_PROTOCOL": PROTOCOL,
    }


def backend_limits(owner: Identity | None) -> str:
    """The resource limits the trampoline sets, as ``name=value`` pairs; the processes of the user only when the
    backend has a user of its own (otherwise the limit would count the host's processes too)."""
    limits = {**LIMITS, **({"nproc": NPROC} if owner is not None else {})}
    return ",".join(f"{name}={value}" for name, value in limits.items())


def backend_cwd(where: Placement, owner: Identity | None) -> Path:
    """Where the backend's process starts: it starts as root, and root without CAP_DAC_READ_SEARCH cannot enter the
    data directory of the backend's user, so a backend with a user of its own starts in / and the trampoline, once it
    has taken that user, changes into its HOME, the data directory."""
    return Path("/") if owner is not None and os.name == "posix" else where.data


def user_argument(owner: Identity | None, keep_root: bool = False) -> str:
    """The user the trampoline takes, ``uid:gid``; for a backend that keeps the host's user, SAME_USER, which the
    trampoline refuses when that user is root, or KEEP_ROOT when ``keep_root`` says root may run it."""
    if owner is not None:
        return f"{owner.uid}:{owner.gid}"
    return KEEP_ROOT if keep_root else SAME_USER


def backend_command(where: Placement, entry: str, owner: Identity | None = None, keep_root: bool = False) -> list[str]:
    """The command of a backend: on POSIX the trampoline (the host's Python, isolated, closing every descriptor but
    0, 1 and 2, taking the backend's user, changing into HOME and setting the limits), then the environment's Python,
    isolated from PYTHON* variables, the user's site and the current directory, the launcher, then the entry.

    The trampoline takes the user itself (setgroups, setresgid, setresuid, then a check of the real, effective and
    saved IDs, the groups and the capabilities), rather than the host passing ``user``, ``group`` and ``extra_groups``
    to the event loop's subprocess_exec: uvloop, which uvicorn runs the host on when it is installed, refuses those
    arguments, and ignores ``close_fds``, so the trampoline closes the descriptors too, as root, before the drop.
    Without ``owner`` it refuses to go on as root, unless ``keep_root`` (``evo-agents plugin test`` only)."""
    backend = [str(where.python), "-I", "-B", "-u", "-X", "utf8", "-c", LAUNCHER, str(where.code / entry)]
    if os.name != "posix":
        return backend
    user = user_argument(owner, keep_root)
    return [sys.executable, "-I", "-S", "-c", TRAMPOLINE, user, backend_limits(owner), *backend]
