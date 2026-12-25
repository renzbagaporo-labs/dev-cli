"""A worktree's shared files and their log, the page's addresses, and starting the server that has it."""

import contextlib
import fcntl
import functools
import itertools
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from common.runtime import CONFIG, ENTRY, SHARE, Fail, read_lines, tmux, unmarked
from common.sessions import pane_session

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


def share_file(share, src, name, note, sender, session_id="", pane="", upload="", agent="", by="", to="", to_name=""):
    """Write src, a file object, into the folder share as a new file named for now and name, and log it; its entry.

    agent is the id of the agent the file is from, by the name it has now; to and to_name are those of the one agent it is
    for, by dev tell.

    upload names one sending of a file: when the log has it, as after an answer that got lost, src is not kept and
    the entry is the one there.

    Only share is made, never .dev or the folder above it, unless that folder is a main checkout,
    whose .dev dev does not make: a worktree's .dev that is gone was taken by dev rm, and an upload
    then is refused rather than taken and lost, or made a folder that blocks the worktree's return.
    """
    if share.is_symlink():
        raise Fail(f"{share} is a link, which dev share does not write through")
    try:
        share.mkdir(parents=(share.parent.parent / ".git").is_dir(), exist_ok=True)
    except FileNotFoundError:
        raise Fail(f"{share.parent} is gone, as dev rm takes it; nothing is shared")
    try:
        return write_share(share, src, name, note, sender, session_id, pane, upload, agent, by, to, to_name)
    except FileNotFoundError:
        raise Fail(f"{share} went while the file was written, as dev rm takes it; nothing is shared")


def write_share(share, src, name, note, sender, session_id, pane, upload, agent, by, to, to_name):
    if (share / "log.jsonl").is_symlink():
        raise Fail(f"{share / 'log.jsonl'} is a link, which dev share does not write through")
    # A file being written has a leading dot, which safe_name gives none, so none that was shared is taken for one.
    for part in share.glob(".*.part"):  # Left by a server that was killed: whoever writes one holds its lock.
        with contextlib.suppress(OSError), part.open("rb") as left:
            if time.time() - part.stat().st_mtime > 5:
                fcntl.flock(left, fcntl.LOCK_EX | fcntl.LOCK_NB)
                part.unlink()
    stem = Path(time.strftime("%Y%m%d-%H%M%S-") + safe_name(name[-100:]))
    for n in itertools.count():
        target = share / (f"{stem.stem}-{n}{stem.suffix}" if n else stem.name)
        part = target.with_name(f".{target.name}.part")
        try:
            out = part.open("xb")  # "x" claims the name; only its holder renames onto target.
        except FileExistsError:
            continue
        if not target.exists():  # Checked after the claim, as the last holder may have just renamed.
            break
        out.close()
        part.unlink()
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "from": sender, "file": target.name,
             "name": safe_name(name[-100:]), "size": 0, "note": note,
             **({"session": session_id} if session_id else {}),
             **({"pane": pane} if pane else {}), **({"upload": upload} if upload else {}),
             **({"agent": agent, "by": by} if agent else {}), **({"to": to, "to_name": to_name} if to_name else {})}
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    try:
        with out:
            fcntl.flock(out, fcntl.LOCK_EX)
            shutil.copyfileobj(src, out, 1 << 20)
            out.flush()
            entry["size"] = part.stat().st_size
            with os.fdopen(os.open(share / "log.jsonl", flags, 0o644), "a") as log:
                fcntl.flock(log, fcntl.LOCK_EX)  # The server's threads and dev share append alike.
                if upload and (sent := next((e for e in read_log(share) if e.get("upload") == upload), None)):
                    part.unlink()
                    return sent
                part.rename(target)
                log.write(json.dumps(entry) + "\n")
        return entry
    except BaseException:  # Only on failure: once renamed, the .part name may be another upload's.
        part.unlink(missing_ok=True)
        raise


def read_log(share):
    """The entries of the log in the folder share: those with a file and a time, as anything can append to it."""
    if share.is_symlink() or (share / "log.jsonl").is_symlink():
        return []
    return [entry for entry in read_lines(share / "log.jsonl")
            if isinstance(entry.get("file"), str) and isinstance(entry.get("time"), str)]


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
    counts it as busy. One that cannot start is reported, and the session opens all the same."""
    if server_running():
        return
    result = subprocess.run([sys.executable, str(ENTRY), "__serve"], cwd="/", text=True, env=unmarked(),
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
