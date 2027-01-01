"""A worktree's shared files and their log, the page's addresses, and starting the server that has it."""

import contextlib
import errno
import fcntl
import functools
import io
import itertools
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from common.runtime import CONFIG, ENTRY, SHARE, Fail, objects_in, tmux, unmarked
from common.sessions import pane_session
from common.units import in_unit

def terminal_on():
    """Whether the page has a terminal: unless "terminal" is false in share.json."""
    try:
        return json.loads((CONFIG / "share.json").read_text()).get("terminal") is not False
    except FileNotFoundError:
        return True
    except (OSError, ValueError, AttributeError, RecursionError):
        return False  # A file that cannot be read may be the one that turns it off.


def share_config():
    """(url, port, hosts) from $XDG_CONFIG_HOME/dev-cli/share.json, for you to write: the base URL, ""
    when unset, the port, 8765 when unset, and more host names the pages may be asked for by."""
    path = CONFIG / "share.json"
    try:
        config = json.loads(path.read_text())
        if not isinstance(config, dict):
            raise ValueError("not an object, as {\"url\": …} is")
        url, port, hosts = config.get("url") or "", config.get("port") or 8765, config.get("hosts") or []
        if url and (not isinstance(url, str) or site(url) is None):
            raise ValueError(f"url is no http:// or https:// address: {json.dumps(url)}")
        if not str(port).isdecimal() or not 0 < int(port) < 65536:
            raise ValueError(f"port is no port number: {json.dumps(port)}")
        if not isinstance(hosts, list) or not all(isinstance(host, str) for host in hosts):
            raise ValueError(f"hosts is no list of names: {json.dumps(hosts)}")
    except FileNotFoundError:
        return "", 8765, []
    except (OSError, ValueError, RecursionError) as error:
        raise Fail(f"{path}: {error}")
    return url.rstrip("/"), int(port), hosts


@functools.cache
def base_url():
    """The configured URL, as a reverse proxy serves the pages over HTTPS, else http://<address>:<port>: the
    address your terminal reached this machine at, SSH_CONNECTION's third field, else the host name. In tmux
    the connection is the current pane's session's, which each attach updates, and the shell's copy is what
    the pane started with."""
    url, port, _ = share_config()
    if url:
        return url
    conn = os.environ.get("SSH_CONNECTION", "")
    if os.environ.get("TMUX_PANE"):
        found = pane_session(os.environ["TMUX_PANE"])
        env = found and tmux("show-environment", "-t", f"={found}", "SSH_CONNECTION", check=False)
        if env and env.returncode == 0:
            conn = env.stdout.strip().partition("=")[2]  # Empty for -SSH_CONNECTION: the attach was local.
    host = (conn.split()[2:3] or [""])[0].strip("[]")
    if host.startswith("::ffff:") and "." in host:
        host = host.removeprefix("::ffff:")  # IPv4 reached through an IPv6 socket.
    if not host or ":" in host:  # IPv6, which the listener on 0.0.0.0 does not serve; dev_share_url can.
        host = socket.gethostname()
    return f"http://{host}:{port}"


def page_url(name):
    """The share page of the session name, <repo>/<name> or <repo>."""
    return f"{base_url()}/{name}/"


def safe_name(name):
    """A file name with only letters, digits, . _ and -, not hidden."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).lstrip(".") or "file"


def path_of(file):
    """The path of an open file, links resolved, None where the system does not tell. By its name one could get another
    file, as an agent may change a folder in it meanwhile."""
    with contextlib.suppress(OSError):
        if sys.platform == "darwin":
            return Path(os.fsdecode(fcntl.fcntl(file, fcntl.F_GETPATH, bytes(1024)).partition(b"\0")[0]))
        return Path(os.readlink(f"/proc/self/fd/{file.fileno()}"))
    return None


def open_file(path, within=None):
    """The file at path, opened to be read. Only a regular one: a device or a pipe has no end. With within, folders, only
    one that is in one of them, links resolved."""
    if not stat.S_ISREG(os.stat(path).st_mode):  # Before it is opened, which a device may act on.
        raise Fail(f"{path} is not a regular file")
    file = os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb")
    try:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):  # Another has come in its place.
            raise Fail(f"{path} is not a regular file")
        if within is not None:
            real = path_of(file)
            if not real or not any(folder in real.parents for folder in within):
                raise Fail(f"{path} is not in {' or '.join(map(str, within))}, and an agent's tools take files from there alone. "
                           "The developer can send it with dev in a shell")
    except BaseException:
        file.close()
        raise
    return file


@contextlib.contextmanager
def share_folder(root, linked):
    """(.dev/share of the folder root, open, its path). Whatever is made, renamed or removed there goes by the open folder,
    never by its path, as an agent may put a link in the place of a folder on the way. No link is followed below root, but
    for .dev, which the developer may have put elsewhere, with linked.

    Only share is made, never .dev or the folder above it, unless that folder is a main checkout,
    whose .dev dev does not make: a worktree's .dev that is gone was taken by dev wt rm, and an upload
    then is refused rather than taken and lost, or made a folder that blocks the worktree's return.
    """
    with contextlib.ExitStack() as opened:
        def enter(path, flags, **given):
            folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | flags, **given)
            opened.callback(os.close, folder)
            return folder

        path, stay = Path(root), os.O_NOFOLLOW
        try:
            folder = enter(path, 0)
            for name, make, flags in ((".dev", (path / ".git").is_dir(), 0 if linked else stay), ("share", True, stay)):
                path /= name
                if make:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(name, dir_fd=folder)
                folder = enter(name, flags, dir_fd=folder)
        except FileNotFoundError:
            raise Fail(f"{Path(root) / '.dev'} is gone, as dev wt rm takes it; nothing is shared")
        except OSError as error:
            if error.errno not in (errno.ENOTDIR, errno.ELOOP):
                raise
            raise Fail(f"{path} is a link, or no folder, which " + (
                "dev web share does not write through" if linked else "an agent's tools do not write through; the developer can use dev in "
                "a shell"))
        yield folder, path


NOTE_MAX = 4000  # Characters; what is longer is cut there.


def share_file(root, src, name, note, sender, session="", pane="", upload="", agent="", by="", to="", to_name="", linked=True):
    """Write src, a file object, into .dev/share of the folder root as a new file named for now and name, and log it; its
    entry. linked is as for share_folder.

    agent is the id of the agent the file is from, by the name it has now; to and to_name are those of the one agent it is
    for, by dev agent tell.

    upload names one sending of a file: when the log has it, as after an answer that got lost, src is not kept and
    the entry is the one there.
    """
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "from": sender, "file": "", "name": safe_name(name[-100:]), "size": 0,
             "note": note[:NOTE_MAX], **({"session": session} if session else {}),
             **({"pane": pane} if pane else {}), **({"upload": upload} if upload else {}),
             **({"agent": agent, "by": by} if agent else {}), **({"to": to, "to_name": to_name} if to_name else {})}
    with share_folder(root, linked) as (share, path):
        try:
            return write_share(share, path, src, entry, linked)
        except FileNotFoundError:
            raise Fail(f"{path} went while the file was written, as dev wt rm takes it; nothing is shared")


def write_share(share, path, src, entry, linked):
    """share_file's work in the open folder share, which is the one at path."""
    # A log that is a pipe does not hold it up.
    at = lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666, dir_fd=share)
    # A file being written has a leading dot, which safe_name gives none, so none that was shared is taken for one.
    for part in os.listdir(share):  # Left by a server that was killed: whoever writes one holds its lock.
        if re.fullmatch(r"\..*\.part", part):
            with contextlib.suppress(OSError), open(part, "rb", opener=at) as left:
                if time.time() - os.fstat(left.fileno()).st_mtime > 5:
                    fcntl.flock(left, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    os.unlink(part, dir_fd=share)
    stem = Path(time.strftime("%Y%m%d-%H%M%S-") + entry["name"])
    for n in itertools.count():
        target = f"{stem.stem}-{n}{stem.suffix}" if n else stem.name
        part = f".{target}.part"
        try:
            out = open(part, "xb", opener=at)  # "x" claims the name; only its holder renames onto target.
        except FileExistsError:
            continue
        if target not in os.listdir(share):  # Looked at after the claim, as the last holder may have just renamed.
            break
        out.close()
        os.unlink(part, dir_fd=share)
    entry["file"] = target
    try:
        with out:
            fcntl.flock(out, fcntl.LOCK_EX)
            shutil.copyfileobj(src, out, 1 << 20)
            out.flush()
            entry["size"] = os.fstat(out.fileno()).st_size
            try:
                log = open("log.jsonl", "a+", errors="replace", opener=at)
            except io.UnsupportedOperation:  # Of a pipe.
                raise Fail(f"{path / 'log.jsonl'} is no regular file, so nothing can be logged in it")
            except OSError as error:
                if error.errno != errno.ELOOP:
                    raise
                raise Fail(f"{path / 'log.jsonl'} is a link, which dev web share does not write through")
            with log:
                if not linked and os.fstat(log.fileno()).st_nlink != 1:
                    raise Fail(f"{path / 'log.jsonl'} is a file somewhere else too, which an agent's tools do not write to")
                fcntl.flock(log, fcntl.LOCK_EX)  # The server's threads and dev web share append alike.
                log.seek(0)
                before = logged(log.read()) if entry.get("upload") else []
                if sent := next((e for e in before if e.get("upload") == entry["upload"]), None):
                    os.unlink(part, dir_fd=share)
                    return sent
                if not os.path.samestat(os.stat(path), os.fstat(share)):
                    raise FileNotFoundError  # Another folder is there now, where nobody would find the file.
                line, size = (json.dumps(entry) + "\n").encode(), os.fstat(log.fileno()).st_size
                os.rename(part, target, src_dir_fd=share, dst_dir_fd=share)
                part = ""  # From here on that name may be another upload's.
                try:
                    if os.write(log.fileno(), line) < len(line):  # Not by log, which would try again as it closes.
                        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
                except BaseException:
                    os.unlink(target, dir_fd=share)
                    os.ftruncate(log.fileno(), size)
                    raise
        return entry
    except BaseException:
        if part:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(part, dir_fd=share)
        raise


def logged(text):
    """The entries in the text of a log: those with a file and a time, as anything can append to it."""
    return [entry for entry in objects_in(text) if isinstance(entry.get("file"), str) and isinstance(entry.get("time"), str)]


def read_log(share):
    """logged of the log in the folder share; [] for a link, and for a pipe, which would hold up who reads it."""
    with contextlib.suppress(FileNotFoundError):
        if share.is_symlink() or not stat.S_ISREG((share / "log.jsonl").lstat().st_mode):
            return []
        with open(share / "log.jsonl", errors="replace", opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as log:
            return logged(log.read())
    return []


def server_running():
    """A share server runs. It holds a lock on server.json while it does, which goes when it ends, however it
    ends, so the file one that died or a reboot left reads as stale."""
    SHARE.mkdir(parents=True, exist_ok=True)
    with open(SHARE / "server.json", "a") as file:
        try:
            # Shared: two probes never stand in each other's way, though one still does in a starting
            # server's for an instant, which serve() waits out.
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def start_server():
    """Start the share server unless one runs: detached, in a session of its own outside tmux, so no pane
    counts it as busy, and in a unit of its own. One that cannot start is reported, and the session opens all the same."""
    if server_running():
        return
    result = subprocess.run(in_unit(f"page-{secrets.token_hex(4)}", [sys.executable, str(ENTRY), "__serve"]), cwd="/", text=True, env=unmarked(),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            start_new_session=True)
    if result.returncode and not server_running():
        print(f"dev: the share server did not start: {result.stderr.strip()}", file=sys.stderr)


def configured_sites():
    """The url and hosts of share.json, none of either while it cannot be read, as while it is being edited."""
    with contextlib.suppress(Fail):
        url, _, hosts = share_config()
        return url, hosts
    return "", []


def site(url):
    """(host, port) of a URL, the port its scheme's when it names none; None of what is no web address."""
    try:
        parts = urlsplit(url)
        return (parts.hostname, parts.port or {"https": 443, "http": 80}[parts.scheme]) if parts.hostname else None
    except (ValueError, KeyError):
        return None
