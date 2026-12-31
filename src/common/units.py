"""A systemd unit of its own for what dev starts to outlive the pane it was started in. Without one it is in the pane's, with
all that runs there and in every agent, and systemd ends a unit as a whole once the kernel kills one process of it for memory."""

import os
import pwd
import shlex
import shutil
from pathlib import Path


def in_unit(name, command, memory=0, refused=None):
    """command, given as its words, so that it runs in dev-cli-<name>.scope of your systemd user manager with all it starts:
    the same process, on the same terminal, with the same environment. The scope goes when the last of them ends. Of what is in
    it the kernel kills one process alone when memory runs out, or when they have more than memory bytes, if given. Where no
    user manager answers, or takes the scope, command runs as it is; but where there is one, not without the limit: then what
    systemd said is written to the file refused, and the process ends."""
    if without():
        return command
    bus, busctl = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "bus", shutil.which("busctl")
    unit = f"dev-cli-{name}.scope"
    limit = ["MemoryMax", "t", str(memory), "MemorySwapMax", "t", "0"] if memory else []

    def scope(*more):  # systemd-run would do, but a command it cannot make a scope for does not run at all.
        properties = ["PIDs", "au", "1", "$$", "CollectMode", "s", "inactive-or-failed", *limit, *more]
        words = [busctl, "--timeout=2", f"--address=unix:path={bus}", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                 "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))", unit, "fail",
                 str(2 + len(limit + [*more]) // 3), *properties, "0"]
        return " ".join(word if word == "$$" else shlex.quote(word) for word in words)

    # A systemd before 253 has no OOMPolicy for a scope, and ends none for memory. The process is moved after the answer.
    within = f"grep -qF {unit} /proc/$$/cgroup"
    moved = f"n=0; until {within} || [ $((n += 1)) -gt 50 ]; do sleep 0.02; done; {within}"
    first, second = scope("OOMPolicy", "s", "continue"), scope()
    script = f'({{ {first} || {second}; }} && {{ {moved}; }}) </dev/null >/dev/null 2>&1; exec "$@"'
    if memory:
        # Whatever the calls said, where the process is counts: one can make the scope and fail for want of an answer in time.
        # The words are those of the calls when both failed.
        script = (f"dev_cli_said=$( {{ a=$({first} 2>&1 >/dev/null) || b=$({second} 2>&1 >/dev/null) || printf '%s\\n' \"$a\" \"$b\"; "
                  f'{moved}; }} </dev/null ) && exec "$@"; echo "$dev_cli_said" > {shlex.quote(str(refused))}; exit 1')
    return ["/bin/sh", "-c", script, "dev", *command]


def without():
    """Why in_unit runs a command as it is, "" where it does not."""
    if not shutil.which("busctl") or not os.path.exists(Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "bus"):
        return "no user manager of systemd answers here"
    return "" if lasts() else "systemd's user manager would end this at your last logout; loginctl enable-linger has it run on"


def lasts():
    """Whether the user manager runs as long as this process may: it ends with your last login unless you let it linger, and
    this process only when it is one of the manager's already, as in a pane of a tmux that uses systemd."""
    try:
        return (f"/user@{os.getuid()}.service/" in Path("/proc/self/cgroup").read_text()
                or os.path.exists(f"/var/lib/systemd/linger/{pwd.getpwuid(os.getuid()).pw_name}"))
    except (OSError, KeyError):
        return False
