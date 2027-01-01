"""A terminal in the page: a tmux client on a worktree's session, over a WebSocket."""

import contextlib
import fcntl
import json
import os
import pty
import re
import secrets
import select
import signal
import socket
import struct
import subprocess
import termios
import threading
import time

from common.runtime import BROWSER, WEB, tmux

class Terminal:
    """A terminal in the browser on a dev session: a tmux client on a pty, in a tmux session of its own that shares the
    dev session's windows, so that each browser and your own terminal can look at another window.

    From the page: {"size": [columns, rows]}, {"at": "<window>.<pane>"} to go there, {"fit": true} to have the window
    take this terminal's size though another is on it, and {"ping": 1}, answered {"pong": 1}. To the page:
    {"window": [columns, rows], "shared": whether another terminal is on the window} and {"ended": 1}."""
    LOOK = 2  # seconds between looks at who else is on the window
    PING = 30  # seconds between pings, which keep a proxy from dropping a quiet connection

    def __init__(self, handler, full, folder, admission):
        self.handler, self.full, self.folder = handler, full, folder
        self.admission = admission  # What the page got in by; the terminal ends when that no longer stands.
        self.server, self.sock = handler.server, handler.connection
        self.name, self.lock = f"{WEB}{secrets.token_hex(3)} {full[3:]}", threading.Lock()
        self.fit, self.ignoring, self.said, self.process = False, True, None, None
        self.goes_on = False  # Whether the page is to open it again by itself, at the release that takes over.

    def run(self, size, at):
        size = [int(n) for n in size.split("x")] if re.fullmatch(r"\d{1,4}x\d{1,4}", size) else [80, 24]
        self.pty, tty = pty.openpty()
        self.resize(size)
        go = self.going(at)
        self.server.terminals.add(self)  # Before its session is there, which would look left behind.
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        # Its size counts for nothing until look() finds nobody else on the window. The session is ended by hand, in
        # end(), never by destroy-unattached: tmux 3.5a can crash on that, every session with it, as a client detaches.
        command = ["tmux", "-u", "-T", "256,RGB,clipboard,mouse", "new-session", "-t", f"={self.full}", "-s", self.name,
                   "-c", str(self.folder), "-f", "ignore-size", ";", "set-option", "-t", self.name, "mouse", "on",
                   ";", "set-option", "-t", self.name, BROWSER, "1", *([";", *go] if go else [])]
        try:
            self.process = subprocess.Popen(command, stdin=tty, stdout=tty, stderr=tty, cwd="/", start_new_session=True,
                                            env={**env, "TERM": "xterm-256color", "COLORTERM": "truecolor"})
        except OSError:
            os.close(self.pty)
            self.server.terminals.discard(self)
            raise
        finally:
            os.close(tty)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 15)  # On a slow link tmux skips, not we queue.
        output = threading.Thread(target=self.write_page, daemon=True)
        output.start()
        try:
            self.read_page()
        except (OSError, ValueError):
            pass  # The page is gone, or speaks no WebSocket.
        finally:
            self.end()  # Which ends the output too.
            output.join()
            os.close(self.pty)
            self.server.terminals.discard(self)

    def end(self):
        self.process.terminate()
        self.process.wait()
        tmux("kill-session", "-t", f"={self.name}", check=False)

    def going(self, at):
        """The tmux command that goes to a window.pane, [] when at is none. A pane that is there already is left."""
        if not re.fullmatch(r"\d{1,6}\.\d{1,6}", at if isinstance(at, str) else ""):
            return []
        return ["select-window", "-t", f"{self.name}:{at.partition('.')[0]}", ";", "select-pane", "-t", f"{self.name}:{at}"]

    def resize(self, size):
        columns, rows = (min(max(int(n), 2), 1000) for n in size)
        fcntl.ioctl(self.pty, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
        self.tell_tmux()

    def tell_tmux(self):
        """Have tmux look at the pty's size again; no kernel does, as the pty is no controlling terminal. It also makes
        this the last used terminal of its window, whose size the window takes."""
        if self.process and self.process.poll() is None:
            os.kill(self.process.pid, signal.SIGWINCH)

    # The page's messages.

    def read_page(self):
        kind, parts = 0, []
        while True:
            head = self.take(2)
            final, code, masked, size = head[0] & 0x80, head[0] & 0x0F, head[1] & 0x80, head[1] & 0x7F
            if size > 125:
                size = int.from_bytes(self.take(2 if size == 126 else 8), "big")
            if not masked or size > 1 << 20:
                raise ValueError("no message of a browser's")
            mask, data = self.take(4), self.take(size)
            long = (mask * (size // 4 + 1))[:size]
            data = (int.from_bytes(data, "big") ^ int.from_bytes(long, "big")).to_bytes(size, "big")
            if code == 8:
                return
            if code == 9:
                self.send(data, 10)
            if code > 7:
                continue
            kind, parts = code or kind, [*(parts if not code else []), data]
            if sum(map(len, parts)) > 1 << 20:
                raise ValueError("too long")
            if final:
                self.heard(kind, b"".join(parts))

    def take(self, size):
        data = self.handler.rfile.read(size)
        if len(data) < size:
            raise ConnectionError("the page is gone")
        return data

    def heard(self, kind, data):
        if kind == 2:
            while data:
                data = data[os.write(self.pty, data):]
            return
        said = json.loads(data)
        if not isinstance(said, dict):
            raise ValueError("no message of the page's")
        if isinstance(said.get("size"), list) and len(said["size"]) == 2:
            self.resize(said["size"])
        if go := self.going(said.get("at")):
            tmux(*go, check=False)
        if "fit" in said:
            self.fit = bool(said["fit"])
        if "ping" in said:
            self.send(b'{"pong": 1}', 1)
        else:
            self.look()

    # And what goes to it.

    def send(self, data, code=2):
        size = len(data)
        head = bytes([0x80 | code]) + (bytes([size]) if size < 126 else b"\x7e" + size.to_bytes(2, "big") if size < 1 << 16
                                       else b"\x7f" + size.to_bytes(8, "big"))
        with self.lock:
            self.sock.sendall(head + data)

    def write_page(self):
        looked = pinged = time.monotonic()
        with contextlib.suppress(OSError):
            while True:
                if select.select([self.pty], [], [], self.LOOK)[0]:
                    try:
                        data = os.read(self.pty, 1 << 14)
                    except OSError:  # EIO: tmux has left the pty.
                        data = b""
                    if not data:
                        if not self.goes_on:
                            self.send(b'{"ended": 1}', 1)
                        self.send(b"", 8)
                        break
                    self.send(data)
                now = time.monotonic()
                if now - looked > self.LOOK or self.said is None:
                    looked = now
                    self.look()
                if now - pinged > self.PING:
                    pinged = now
                    self.send(b"", 9)
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)  # So read_page ends too.

    def look(self):
        """See who else is on the window. While your own terminal is, the window keeps the size it has there, unless the
        page asked to fit; alone, it takes this one's. When the dev session is gone, end."""
        out = tmux("list-clients", "-F", "c\t#{session_name}\t#{window_id}\t#{client_name}\t#{window_width}\t#{window_height}",
                   ";", "list-sessions", "-F", "s\t#{session_name}", check=False).stdout
        lines = [line.split("\t") for line in out.splitlines()]
        if ["s", self.full] not in lines:
            tmux("kill-session", "-t", f"={self.name}", check=False)
            return
        clients = [line[1:] for line in lines if line[0] == "c" and len(line) == 6]
        own = next((c for c in clients if c[0] == self.name), None)
        if not own:
            return  # Not attached yet.
        shared = any(c[1] == own[1] and not c[0].startswith(WEB) for c in clients)
        ignore = shared and not self.fit
        if ignore != self.ignoring:
            self.ignoring = ignore
            tmux("refresh-client", "-t", own[2], "-f", "ignore-size" if ignore else "!ignore-size", check=False)
            self.tell_tmux()
        said = {"window": [int(own[3]), int(own[4])], "shared": shared}
        if said != self.said:
            self.said = said
            self.send(json.dumps(said).encode(), 1)
