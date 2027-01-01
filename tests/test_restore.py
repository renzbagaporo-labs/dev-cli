"""What a session had open comes back when it is opened again: how it is saved, what is asked, and what is started."""

import contextlib
import fcntl
import json
import os
import pty
import re
import shlex
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import types
import unittest
import unittest.mock
from pathlib import Path

from support import DEV, DevCase, Terminal, but, fresh
from test_rename import KEEPS

sys.path.insert(0, str(DEV.parent))
from cli import archive  # noqa: E402
from common import agents, conversations, layouts, renames, sessions  # noqa: E402


class RestoreCase(DevCase):
    keeps = True

    def setUp(self):
        super().setUp()
        self.agent_setup()
        for kind in ("claude", "codex", "agy", "opencode"):
            (self.root / "bin" / kind).write_text(KEEPS)
        # As a shell of yours has it: tmux has no such PATH.
        (self.home / ".profile").write_text(f"export PATH={self.root / 'bin'}:$PATH FROM_PROFILE=yes\n")
        self.addCleanup(self.end_keeping)

    def end_keeping(self):
        self.sh("tmux", "kill-server", check=False)

    def saved(self, name="one"):
        """What the file has, with what is of the first tmux server beside the rest."""
        with contextlib.suppress(OSError, ValueError, AttributeError):
            saved = json.loads(layouts.file_of(self.wt(name)).read_text())
            return {**saved, **next(iter(saved.get("open", {}).values()), {})}
        return {}

    def windows(self, name="one"):
        return self.saved(name).get("windows") or []

    def conversations(self):
        return {f.stem: json.loads(f.read_text()) for f in (self.home / ".local/share/dev-cli/conversations").glob("*.json")}

    def window(self, name="", folder=None, line="", session="one"):
        """A window of the session, with line typed in it; its pane."""
        pane = self.sh("tmux", "new-window", "-P", "-F", "#{pane_id}", "-t", f"={self.full(f'proj/{session}')}:", *(["-n", name] if name else []),
                       "-c", str(folder or self.wt(session))).stdout.strip()
        if line:
            self.sh("tmux", "send-keys", "-t", pane, line, "Enter")
        return pane

    def agent(self, line, name="", **more):
        """An agent in a window of its own; its name in herdr-core."""
        before = len(self.starts())
        ref = self.start_agent(self.window(name, **more), kind=line)
        self.wait_for(lambda: len(self.starts()) > before, "its start")
        return ref

    def starts(self):
        file = self.home / "starts.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def live(self):
        return {t["name"]: t for t in self.hc_live()}

    def ids(self):
        return {name: t["labels"]["dev.id"] for name, t in self.live().items()}

    def certain(self, count, name="one"):
        """Wait until so many conversations are kept as certain, and every agent is in the file of its session."""
        self.wait_for(lambda: sum(bool(one["session"]) for one in self.conversations().values()) == count, "the conversations")
        self.wait_for(lambda: {*self.ids().values()} == {*layouts.agents_in(self.windows(name)), *self.saved(name).get("loose", [])}, "the agents to be saved")

    def panes(self, name="one"):
        """[(the window's name, "" for one that follows its program, its layout but for the sizes, whether it is active, whether
        zoomed, [(a pane's folder, whether it is active)])]"""
        found = {}
        for line in self.sh("tmux", "list-panes", "-s", "-t", f"={self.full(f'proj/{name}')}", "-F", "#{window_index}\t#{window_name}\t"
                            "#{automatic-rename}\t#{window_layout}\t#{window_active}\t#{window_zoomed_flag}\t#{pane_active}\t#{pane_current_path}").stdout.splitlines():
            index, own, follows, layout, active, zoomed, chosen, folder = line.split("\t")
            found.setdefault(int(index), (own if follows == "0" else "", re.sub(r"[\da-f]+", "", layout), active, zoomed, []))[4].append((folder, chosen))
        return [found[index] for index in sorted(found)]

    def screen(self, pane):
        said = self.sh("tmux", "capture-pane", "-p", "-J", "-S", "-", "-t", pane, check=False).stdout
        return re.sub(" +$", "", said, flags=re.M)  # -J keeps the spaces at the end of a line with an older tmux.

    def screens(self, name="one"):
        return "\n".join(self.screen(pane) for pane in self.sh("tmux", "list-panes", "-s", "-t", f"={self.full(f'proj/{name}')}",
                                                              "-F", "#{pane_id}", check=False).stdout.split())

    def go_down(self):
        """All of dev's ends at once, as with the power: tmux, herdr-core, the agents, and dev in its panes."""
        tmux = self.sh("tmux", "display-message", "-p", "#{pid}", check=False).stdout.split()
        under = [t["pid"] for t in self.hc_live()]
        status = self.hc_said("server.status")
        core = [one["pid"] for one in (status, *status.get("holders", []))] if status else []
        for pid in map(int, [*tmux, *core, *under]):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        self.wait_for(lambda: self.sh("tmux", "list-sessions", check=False).returncode, "tmux to be gone")
        self.wait_for(lambda: not self.hc_live(), "herdr-core to be gone")

    def asked(self, *args, **more):
        """dev on a terminal, once it asks whether to bring it all back."""
        terminal = Terminal(self, sys.executable, str(DEV), "wt", "open", *(args or ["one"]), **more)
        self.wait_for(lambda: "[Y/n]" in terminal.text(), f"the question, not {terminal.text()!r}")
        return terminal

    def reopen(self, answer="\n", *args, **more):
        terminal = self.asked(*args, **more)
        said = " ".join(terminal.text().split())  # Whatever the width it is wrapped to.
        terminal.type(answer)
        return said

    def back(self, ids):
        """Wait until just these agents, {name: id}, run, idle, and nothing waits any more."""
        self.wait_for(lambda: self.ids() == ids and all((t.get("status") or {}).get("state") == "idle" for t in self.live().values()),
                      f"{ids}, not {self.ids()}")
        self.wait_for(lambda: "restore" not in self.saved(), "nothing to wait")


class SaveTests(RestoreCase):
    def test_what_is_open_is_saved_for_you_alone_and_what_you_close_is_not(self):
        self.dev("wt", "open", "one")
        self.assertEqual({}, self.saved().get("restore", {}))
        (self.wt("one") / "sub").mkdir()
        gone = self.window("mine", self.wt("one") / "sub", "sleep 1234")
        self.wait_for(lambda: len(self.windows()) == 2 and self.windows()[1]["panes"][0].get("ran") == ["sleep 1234"], "the program")
        self.assertEqual(["", "mine"], [window["name"] for window in self.windows()])
        self.assertEqual([str(self.wt("one")), str(self.wt("one") / "sub")], [window["panes"][0]["folder"] for window in self.windows()])
        file = layouts.file_of(self.wt("one"))
        self.assertEqual(0o600, file.stat().st_mode & 0o777)
        stamp = file.stat().st_mtime_ns
        time.sleep(2 * layouts.EVERY + 0.5)
        self.assertEqual(stamp, file.stat().st_mtime_ns)  # Written only when something changed.
        self.sh("tmux", "kill-window", "-t", gone)
        self.wait_for(lambda: len(self.windows()) == 1, "the window you closed to be forgotten")
        self.assertEqual("", self.git("status", "--porcelain", where=self.wt("one")).stdout)

    def test_a_session_that_ends_as_a_whole_leaves_what_was_there_last(self):
        self.dev("wt", "open", "one")
        for name in ("a", "b", "c"):
            self.window(name)
        self.wait_for(lambda: len(self.windows()) == 4, "the windows")
        # One by one, as when what runs in them ends before tmux does.
        for name in ("c", "b"):
            self.sh("tmux", "kill-window", "-t", f"={self.full('proj/one')}:{name}")
            time.sleep(1)
        self.sh("tmux", "kill-server")
        time.sleep(layouts.EVERY + 1)
        self.assertEqual(["", "a", "b", "c"], [window["name"] for window in self.windows()])

    def test_dev_ends_no_hook_of_yours_and_saves_no_session_of_yours_nor_a_browsers(self):
        self.dev("wt", "open", "one")
        self.sh("tmux", "set-hook", "-g", "after-new-window", "display-message hi")
        hooks = self.sh("tmux", "show-hooks", "-g").stdout
        self.sh("tmux", "new-session", "-d", "-s", "yours", "-c", str(self.main))
        self.sh("tmux", "new-session", "-d", "-t", f"={self.full('proj/one')}", "-s", "web-1")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.assertEqual(hooks, self.sh("tmux", "show-hooks", "-g").stdout)
        self.assertEqual("", self.sh("tmux", "show-hooks", "-t", f"={self.full('proj/one')}:").stdout)
        self.assertFalse(layouts.file_of(self.main).exists())
        self.assertEqual(self.full("proj/one"), self.sh("tmux", "display-message", "-p", "-t", self.saved()["session"], "#{session_name}").stdout.strip())

    def test_the_prompt_of_an_agent_on_a_command_line_is_not_saved(self):
        for line, kept in (("claude -p 'a secret'", "claude -p"), ("codex -m x exec 'a secret'", "codex exec -m x"),
                           ("timeout 9 claude --model opus -p 'a secret'", "timeout 9 claude --model opus -p"),
                           ("env A=b npx codex 'a secret'", "env A=b npx codex"), ("grok 'a secret'", "grok"),
                           ("vim claude notes", "vim claude notes"), ("npm run dev", "npm run dev"), ("env", "env"), ("grep claude x", "grep claude x")):
            self.assertEqual(kept, shlex.join(layouts.without_prompt(shlex.split(line))), line)

    def test_a_pane_whose_agent_you_quit_has_what_runs_there_since_without_a_prompt(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        target = f"={self.full('proj/one')}:a"
        self.sh("tmux", "send-keys", "-t", target, "C-d")
        self.wait_for(lambda: not self.conversations() and not layouts.agents_in(self.windows()), "it to be forgotten")
        self.sh("tmux", "send-keys", "-t", target, f"{self.root}/bin/grok 'a secret'", "Enter")
        self.wait_for(lambda: self.windows()[1]["panes"][0].get("ran"), "the program")
        self.assertEqual(["grok"], self.windows()[1]["panes"][0]["ran"])

    def test_a_dev_killed_as_it_saves_leaves_the_file_whole(self):
        self.dev("wt", "open", "one")
        self.window("a")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        before = self.saved()
        code = ("import os, sys; sys.path.insert(0, sys.argv[1]); from common import layouts\n"
                "sys.addaudithook(lambda event, args: event == 'os.rename' and os._exit(9))\n"
                "with layouts.changed(sys.argv[2]) as saved: saved['windows'] = []")
        self.assertEqual(9, self.sh(sys.executable, "-c", code, str(DEV.parent), str(self.wt("one")), check=False).returncode)
        self.assertEqual(before, self.saved())
        self.window("b")
        self.wait_for(lambda: len(self.windows()) == 3, "the next window")

    def test_an_agent_that_crashed_is_offered_until_you_go_on_with_something_else_there(self):
        self.dev("wt", "open", "one")
        name = self.agent("claude", "a")
        self.certain(1)
        os.kill(self.live()[name]["pid"], signal.SIGKILL)
        self.wait_for(lambda: [one["ended"] for one in self.conversations().values() if one["ended"]], "its end")
        time.sleep(3)
        self.assertEqual(1, len(layouts.agents_in(self.windows())))
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "sleep 1234", "Enter")
        self.wait_for(lambda: self.windows()[1]["panes"][0].get("ran") == ["sleep 1234"], "the program")
        self.assertEqual([], layouts.agents_in(self.windows()))

    def test_an_agent_without_a_pane_is_not_forgotten_while_herdr_core_is_down(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        [own] = self.ids().values()
        self.sh("tmux", "kill-window", "-t", f"={self.full('proj/one')}:a")
        self.wait_for(lambda: self.saved().get("loose") == [own], "it to be saved without a pane")
        status = self.hc_said("server.status")
        for pid in (*(t["pid"] for t in self.hc_live()), *(one["pid"] for one in (status, *status["holders"]))):
            os.kill(pid, signal.SIGKILL)
        self.sh("tmux", "new-window", "-d", "-t", f"={self.full('proj/one')}:")
        self.wait_for(lambda: len(self.windows()) == 2, "the next look")
        time.sleep(6)
        self.assertEqual([own], self.saved()["loose"])

    def test_plain_shells_are_not_asked_about_and_any_dev_brings_dev_keep_back(self):
        self.dev("wt", "open", "one")
        for _ in range(2):
            self.sh("tmux", "new-window", "-t", f"={self.full('proj/one')}:", "-c", str(self.wt("one")))
        self.wait_for(lambda: len(self.windows()) == 3, "the windows")
        for pid in self.running("__keep"):
            os.kill(int(pid), signal.SIGKILL)
        self.wait_for(lambda: not self.running("__keep"), "it to be gone")
        self.dev("wt", "ls")
        self.wait_for(lambda: self.running("__keep"), "it to be back")
        self.go_down()
        self.assertNotIn("to restore", self.dev("wt", "ls"))
        self.assertNotIn("open before", self.dev("wt", "open", "one"))

    def test_one_dev_keep_looks_and_it_ends_with_the_last_session(self):
        self.dev("wt", "open", "one")
        self.dev("wt", "open", "two")
        ours = lambda: self.running("__keep")
        self.wait_for(lambda: len(ours()) == 1, "dev __keep")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/two')}")
        time.sleep(layouts.EVERY + 1)
        self.assertEqual(1, len(ours()))
        os.kill(int(ours()[0]), signal.SIGKILL)
        self.wait_for(lambda: not ours(), "it to be gone")
        self.dev("wt", "open", "one")
        self.wait_for(lambda: len(ours()) == 1, "another, by the next dev")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/one')}")
        self.wait_for(lambda: not ours(), "it to end")

    def running(self, word):
        """The dev processes of this test with word on their command line."""
        found = self.sh("pgrep", "-f", f"{DEV} {word}", check=False).stdout.split()
        lock = next(iter((self.home / ".local/share/dev-cli/locks").glob("keep-*")), None)
        return [pid for pid in found if lock and self.holds(pid, lock)]

    @staticmethod
    def holds(pid, file):
        if sys.platform == "linux":
            with contextlib.suppress(OSError):
                return any(os.path.realpath(link.path) == str(file) for link in os.scandir(f"/proc/{pid}/fd"))
            return False
        return str(file) in subprocess.run(["lsof", "-p", pid], capture_output=True, text=True).stdout


class SettleTests(unittest.TestCase):
    """What vanishes counts as closed only when the rest stays."""

    def setUp(self):
        self.now, self.files, self.pane_ids, self.raw = 0.0, {}, ["%1", "%2", "%3"], []
        self.loose, self.file = [], None
        case = self

        class Looks:
            def __init__(self):
                self.sessions = None if case.pane_ids is None else {"$1": {"full": "d0 proj/one", "folder": "/", "server": "s", "socket": "a"}} if case.pane_ids else {}
                self.raw, self.active, self.commands, self.at = [*(case.pane_ids or [])], [], {}, 100

            def scan(self):
                pass

        @contextlib.contextmanager
        def changed(path):
            yield self.files

        self.module = fresh("common.layouts", Look=Looks, changed=changed, file_of=lambda path: self.file, conversation=lambda own: {"id": own}, read=lambda path: json.loads(json.dumps(self.files)),
                            time=but(time, monotonic=lambda: self.now))
        self.saving = self.module.Saving()
        self.saving.keeper = types.SimpleNamespace(seen=set(), saved_as=lambda look, one, saved: {
            "server": "s", "folder": "/", "loose": [*self.loose], "windows": [
                {"name": "", "layout": "", "panes": [{"pane": pane}]} for pane in self.pane_ids]})

    def at(self, now, panes):
        self.now, self.pane_ids = now, panes
        self.saving.step()
        return len(self.files["open"]["a"]["windows"])

    def test_what_vanishes_is_forgotten_only_once_the_rest_stayed(self):
        self.assertEqual(3, self.at(0, ["%1", "%2", "%3"]))
        self.assertEqual([3, 3, 2], [self.at(now, ["%1", "%2"]) for now in (2, 4, 8)])
        self.assertEqual(4, self.at(10, ["%1", "%2", "%4", "%5"]))  # What is new is saved at once.
        self.assertEqual([4, 4, 4, 1], [self.at(12, ["%1", "%2", "%4"]), self.at(16, ["%1"]), self.at(20, ["%1"]), self.at(22, ["%1"])])

    def test_a_session_that_ends_soon_after_keeps_it_unless_only_that_session_does(self):
        self.at(0, ["%1", "%2", "%3"])
        self.assertEqual([3, 3], [self.at(2, ["%1"]), self.at(9, None)])  # tmux went down.
        self.assertEqual({}, self.saving.waiting)  # So dev __keep ends.
        self.at(10, ["%1", "%2", "%3"])
        self.assertEqual([3, 3, 1], [self.at(12, ["%1"]), self.at(14, []), self.at(18, [])])  # You closed the last one too.

    def test_an_agent_without_a_pane_that_ends_as_its_session_does_is_kept(self):
        loose = lambda: self.files["open"]["a"]["loose"]
        self.loose = ["x"]
        self.at(0, ["%1"])
        self.loose = []
        self.at(2, ["%1"])
        self.assertEqual(["x"], loose())  # dev wt close ends it, and then the session.
        self.at(4, [])
        self.at(12, [])
        self.assertEqual(["x"], loose())
        self.setUp()
        self.loose = ["x"]
        self.at(0, ["%1"])
        self.loose = []
        for now in (2, 4, 8):
            self.at(now, ["%1"])
        self.assertEqual([], loose())  # The session went on without it.

    def test_a_look_that_is_older_than_the_file_is_not_written(self):
        self.at(0, ["%1", "%2", "%3"])
        self.file = types.SimpleNamespace(stat=lambda: types.SimpleNamespace(st_mtime=101))  # As dev saved what it brought back.
        self.assertEqual(3, self.at(2, ["%1", "%2", "%3", "%4"]))
        self.file = types.SimpleNamespace(stat=lambda: types.SimpleNamespace(st_mtime=99))
        self.assertEqual(4, self.at(4, ["%1", "%2", "%3", "%4"]))  # The next look is.

    def test_a_clock_that_was_set_back_does_not_keep_a_look_from_being_written(self):
        self.at(0, ["%1", "%2", "%3"])
        self.file = types.SimpleNamespace(stat=lambda: types.SimpleNamespace(st_mtime=time.time() + 3600))
        self.assertEqual(4, self.at(2, ["%1", "%2", "%3", "%4"]))

    def test_what_another_dev_saved_meanwhile_stays(self):
        self.at(0, ["%1", "%2", "%3"])
        self.at(2, ["%1"])
        self.files["open"]["a"]["windows"] = self.files["open"]["a"]["windows"][:2]
        self.assertEqual(2, self.at(9, []))


class RestoreTests(RestoreCase):
    def test_all_comes_back_after_the_machine_went_down(self):
        self.dev("wt", "open", "one")
        wt = self.wt("one")
        (wt / "sub/.dev").mkdir(parents=True)
        claude = self.agent("claude --model opus 'a prompt'", "a")
        codex = self.agent("codex -s read-only", folder=wt / "sub")
        first = self.window("many", wt / "sub", "sleep 4321")
        for way in ("-h", "-v"):
            self.sh("tmux", "split-window", way, "-t", first, "-c", str(self.main))
        self.sh("tmux", "resize-pane", "-Z", "-t", first)
        self.sh("tmux", "select-window", "-t", f"={self.full('proj/one')}:2")
        self.certain(2)
        self.wait_for(lambda: len(self.windows()) == 4 and self.windows()[3]["panes"][0].get("ran") and self.windows()[3]["zoomed"], "the program")
        self.wait_for(lambda: self.windows()[2]["active"], "the active window")
        before, ids, starts = self.panes(), self.ids(), self.starts()
        self.assertNotIn("a prompt", json.dumps([self.saved(), self.conversations()]))
        self.go_down()
        self.assertIn("to restore: 4 windows, 2 agents", self.dev("wt", "ls", "-l"))
        self.assertIn("sleep 4321", self.dev("wt", "ls", "-l"))
        said = self.reopen(size=(20, 70))
        for part in ("proj/one was cut off, with this open by its last change of 2", "1 a: proj-claude-one-1: goes on with its conversation", " in sub: goes on with its conversation",
                     "3 many: 3 panes: 1 a shell in sub, with what ran there, which is not started: sleep 4321",
                     f"2 a shell in {self.main} 3 a shell in {self.main}"):
            self.assertIn(part, said)
        self.back(ids)
        self.assertEqual(before, self.panes())
        again = {one["own"]: one for one in self.starts()[2:]}
        self.assertEqual({one["own"] for one in starts}, {*again})
        self.assertEqual(["--resume", starts[0]["own"], "--model", "opus"], again[starts[0]["own"]]["args"])
        self.assertEqual(["resume", "-C", str(wt / "sub"), starts[1]["own"], "-s", "read-only"], again[starts[1]["own"]]["args"][3:])
        self.assertEqual({claude, codex}, {*self.live()})
        self.assertIn("this ran here, and is not started again:\n\n  sleep 4321", self.screens())
        self.assertFalse(self.sh("pgrep", "-f", "^sleep 4321$", check=False).stdout)
        self.assertNotIn("to restore", self.dev("wt", "ls"))
        # It is all saved as before, and one you quit leaves a shell and does not come back.
        self.assertEqual({*ids.values()}, {*layouts.agents_in(self.windows())})
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "C-d")
        self.wait_for(lambda: ids[claude] not in self.conversations(), "it to be forgotten")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "echo in-$((40 + 2))", "Enter")
        self.wait_for(lambda: "in-42" in self.screen(f"={self.full('proj/one')}:a"), "a shell")
        self.go_down()
        self.assertIn("a: a shell", self.reopen())
        self.back({codex: ids[codex]})

    def test_agents_that_dev_close_ended_come_back_and_those_that_run_on_are_shown(self):
        self.dev("wt", "open", "one")
        name = self.agent("claude")
        self.certain(1)
        ids = self.ids()
        self.dev("wt", "close", "-f", "one")
        self.assertEqual({}, self.live())
        self.reopen()
        self.back(ids)
        self.assertEqual(self.starts()[0]["own"], self.starts()[1]["own"])
        self.wait_for(lambda: not self.sh("pgrep", "-f", f"{self.root}/bin/herdr-core attach {name}$", check=False).returncode, "its pane")
        pid = self.live()[name]["pid"]
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/one')}")
        self.assertIn("proj-claude-one-1: runs still", self.reopen())
        self.wait_for(lambda: not self.sh("pgrep", "-f", f"{self.root}/bin/herdr-core attach {name}$", check=False).returncode, "its pane")
        self.assertEqual((pid, 2), (self.live()[name]["pid"], len(self.starts())))
        # dev wt rename finds in it a pane that starts it again.
        self.wait_for(lambda: "restore" not in self.saved(), "nothing to wait")
        self.dev("wt", "rename", "one", "two", "--yes")
        self.wait_for(lambda: self.ids() == ids and len(self.starts()) == 3, "it to start again")
        self.assertEqual(self.starts()[0]["own"], self.starts()[2]["own"])

    def test_no_and_ctrl_c_and_no_terminal(self):
        self.dev("wt", "open", "one")
        self.agent("claude --verbose")
        self.certain(1)
        self.go_down()
        saved, kept = self.saved(), self.conversations()
        self.asked().type("\x03")
        time.sleep(1)
        self.assertEqual((None, saved, kept), (self.full("proj/one"), self.saved(), self.conversations()))
        out = self.dev("wt", "open", "one")
        self.assertIn("proj/one had 2 windows, 1 agent open before, which wait: dev wt open one in a terminal asks", out)
        self.assertEqual(1, len(self.panes()))
        self.assertIn("to restore: 2 windows, 1 agent", self.dev("wt", "ls", "-l"))
        self.wait_for(lambda: len(self.windows()) == 1, "the plain session to be saved")
        terminal = self.asked()
        terminal.type("n\n")
        self.wait_for(lambda: self.client_session() == "proj/one", "the session")
        self.assertIn(f"cd {self.wt('one')} && claude --resume {self.starts()[0]['own']} --verbose", terminal.text())
        self.assertEqual((1, {}, False), (len(self.panes()), self.conversations(), "restore" in self.saved()))
        self.assertEqual(1, len(self.starts()))
        # In a session that is made then, the first pane has it too, where it does not scroll away.
        self.agent("claude --verbose")
        self.certain(1)
        self.go_down()
        self.reopen("n\n")
        self.wait_for(lambda: self.full("proj/one") and f"claude --resume {self.starts()[1]['own']} --verbose" in self.screens().replace("\n", ""), "it there")

    def test_what_is_declined_is_said_whole_with_the_commands_that_go_on(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / "sub").mkdir()
        self.agent("claude --verbose", "a")
        long = "sleep 4321 " + " ".join(["0"] * 9000)  # More than tmux takes on a command line.
        (self.root / "long.sh").write_text(f"exec {long}\n")
        first = self.window("web", self.wt("one") / "sub", f"sh {self.root / 'long.sh'}")
        self.sh("tmux", "split-window", "-h", "-t", first, "-c", str(self.main), "sleep 4322")
        self.certain(1)
        self.wait_for(lambda: sum(bool(pane.get("ran")) for window in self.windows() for pane in window["panes"]) == 2, "both programs")
        self.go_down()
        terminal = self.asked(size=(40, 200))
        terminal.type("n\n")
        self.wait_for(lambda: self.client_session() == "proj/one", "the session")
        self.wait_for(lambda: "sleep 4322" in self.screens(), "it in the pane")
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("told-*")])
        for said in (terminal.text().partition("not brought back")[2], self.screens()):
            for part in (f"cd {self.wt('one')} && claude --resume {self.starts()[0]['own']} --verbose", "1 a: proj-claude-one-1: goes on with its conversation",
                         f"2 web: 2 panes: 1 a shell in sub, with what ran there: {long}", f"2 a shell in {self.main}, with what ran there:", "sleep 4322"):
                self.assertIn(part, " ".join(said.split()))
        self.assertEqual(1, len(self.starts()))

    def test_what_is_declined_waits_still_when_the_session_cannot_be_made(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        self.go_down()
        tmux, seen = self.root / "bin/tmux", self.root / "seen"
        real = tmux.rename(self.root / "bin/the-tmux")
        # The last word is the file that the session's first pane would read and remove.
        tmux.write_text(f'#!/bin/sh\ncase "$*" in *__told*) for last; do :; done; ls -l "$last" > {seen}; cat "$last" >> {seen}; echo no room >&2; exit 1;; esac\n'
                        f'exec {real} "$@"\n')
        tmux.chmod(0o755)
        terminal = self.asked()
        terminal.type("n\n")
        self.wait_for(lambda: "tmux could not make the session" in terminal.text(), "it to say so")
        self.assertRegex(seen.read_text(), r"^-rw-------[ .+@]")  # For you alone, as it has what ran there.
        self.assertIn(f"claude --resume {self.starts()[0]['own']}", seen.read_text())
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("told-*")])
        real.rename(tmux)
        self.assertEqual("to restore, cut off", self.ls()["proj/one"]["state"])

    def test_an_agent_that_was_cut_off_at_work_is_said_to_have_been(self):
        self.dev("wt", "open", "one")
        names = {word: self.agent("claude", word) for word in ("work", "block", "rest")}
        self.certain(3)
        states = lambda: {word: one["state"] for word, name in names.items() for one in self.conversations().values() if one["ref"] == name}
        # That was idle before as well, so first it is to have taken its turn, and be idle for longer than an agent that is told to end.
        self.sh("herdr-core", "send", names["rest"], "rest", env=self.hc_env())
        self.wait_for(lambda: "got: rest" in self.screens(), "its turn")
        for word in ("work", "block"):
            self.sh("herdr-core", "send", names[word], word, env=self.hc_env())
        time.sleep(conversations.STOPPING + 1)
        self.wait_for(lambda: states() == {"work": "working", "block": "blocked", "rest": "idle"}, "what each does")
        self.go_down()
        said = self.reopen(size=(40, 200))
        for part in ("work: proj-claude-one-1: goes on with its conversation; was at work when it ended",
                     "block: proj-claude-one-2: goes on with its conversation; was waiting for your answer when it ended 3 rest: proj-claude-one-3: goes on with its conversation Bring"):
            self.assertIn(part, said)
        self.wait_for(lambda: "was at work when it ended" in self.screens(), "it in the pane")

    def test_an_agent_in_which_nothing_was_said_did_nothing(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / ".dev/fresh").touch()
        for name in ("a", "b"):
            self.agent("claude", name)
        self.wait_for(lambda: [one["session"] for one in self.conversations().values()] == ["", ""], "that nothing was said to be known")
        self.wait_for(lambda: len(layouts.agents_in(self.windows())) == 2, "both to be saved")
        self.go_down()
        for one, state in zip(self.conversations().values(), ("working", "blocked")):  # As when it asks whether you trust the folder.
            (self.home / f".local/share/dev-cli/conversations/{one['id']}.json").write_text(json.dumps({**one, "state": state}))
        terminal = self.asked(size=(40, 200))
        self.assertEqual(2, " ".join(terminal.text().split()).count("nothing was said in it yet: starts anew"))
        terminal.type("\n")
        self.wait_for(lambda: len(self.live()) == 2 and self.client_session() == "proj/one", "both to be back")
        time.sleep(1)
        for said in (terminal.text(), self.screens()):
            for never in ("was at work", "waited for your answer", "waiting for your answer"):
                self.assertNotIn(never, " ".join(said.split()))

    def test_dev_a_tells_that_something_waits_and_asks_once_it_is_chosen(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        terminal = Terminal(self, sys.executable, str(DEV), "-a")
        self.wait_for(lambda: "proj, cut off" in terminal.text(), "the list")
        terminal.type("one")
        self.wait_for(lambda: "proj/one: cut off: 2 windows, 1 agent to restore, which Enter asks about" in terminal.text(), "the choice")
        terminal.type("\r")
        self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
        terminal.type("\n")
        self.back(ids)

    def test_what_ran_in_a_shell_stays_with_its_pane_until_something_else_ran_there(self):
        self.dev("wt", "open", "one")
        self.window("web", line="sleep 4321")
        self.window("other")
        ran = lambda: [pane.get("ran") for window in self.windows() for pane in window["panes"]]
        self.wait_for(lambda: ran() == [None, ["sleep 4321"], None], "the program")
        for _ in range(2):
            self.go_down()
            self.assertIn("with what ran there, which is not started: sleep 4321", self.reopen())
            self.wait_for(lambda: "not started again:\n\n  sleep 4321" in self.screens() and "restore" not in self.saved(), "it to be back")
            time.sleep(layouts.SETTLE + 2 * layouts.EVERY)
            self.assertEqual([None, ["sleep 4321"], None], ran())
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:web", "sleep 1234", "Enter")
        self.wait_for(lambda: ran()[1] == ["sleep 1234"], "the other program")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:web", "C-c")
        self.wait_for(lambda: ran() == [None, None, None], "nothing to be kept")

    def test_the_question_has_the_name_of_the_conversation_that_is_resumed(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.agent("claude -n 'Mind the gap'", "b")
        self.certain(2)
        self.dev("wt", "ls", "-l")  # Which notes the name it has by then.
        first, second = (start["own"] for start in self.starts())
        for own, title in ((first, "Fix the gauge"), (second, "What it made up")):
            [log] = (self.home / ".claude/projects").glob(f"*/{own}.jsonl")
            with log.open("a") as file:
                file.write(json.dumps({"type": "ai-title", "aiTitle": title}) + "\n")
        self.go_down()
        said = self.reopen(size=(40, 200))
        self.assertIn("1 a: proj-claude-fix-the-gauge: goes on", said)
        self.assertIn("2 b: proj-claude-mind-the-gap: goes on", said)
        self.wait_for(lambda: "dev: proj-claude-fix-the-gauge: goes on" in self.screens(), "it in the pane too")

    def test_a_terminal_that_a_killed_tmux_left_raw_takes_the_answer(self):
        self.dev("wt", "open", "one")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.go_down()
        terminal = Terminal(self, "/bin/sh", "-c", f"stty -icrnl -isig -icanon -echo -opost; exec {sys.executable} {DEV} wt open one")
        self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
        self.assertIn(b"\r\n", terminal.said)
        terminal.type("\r")
        self.wait_for(lambda: self.has_session("proj/one") and len(self.panes()) == 2, "it to be back")

    def test_a_window_is_named_by_the_agent_that_runs_there_and_keeps_a_name_you_gave(self):
        self.dev("wt", "open", "one")
        names = lambda: self.sh("tmux", "list-windows", "-t", f"={self.full('proj/one')}", "-F", "#{window_name}").stdout.split()
        self.agent("claude")
        self.agent("codex", "mine")
        self.wait_for(lambda: names()[1:] == ["claude", "mine"], f"the names, not {names()}")
        self.certain(2)
        self.assertEqual(["", "", "mine"], [window["name"] for window in self.windows()])
        self.go_down()
        self.reopen()
        self.wait_for(lambda: self.has_session("proj/one") and names()[1:] == ["claude", "mine"], "the names after it came back")
        self.wait_for(lambda: self.saved().get("restore") is None and len(self.live()) == 2, "it to be back")
        self.wait_for(lambda: self.sh("pgrep", "-f", "herdr-core attach dev-claude-1$", check=False).stdout, "its pane to be on it")
        time.sleep(1)
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:claude", "C-d")
        self.wait_for(lambda: "claude" not in names() and "python" not in " ".join(names()), "the name of the shell")
        # A dev that is killed leaves no name either.
        name = self.agent("claude")
        self.wait_for(lambda: "claude" in names(), "the name")
        os.kill(agents.returns(self.live()[name])["pid"], signal.SIGKILL)
        self.wait_for(lambda: "claude" not in names(), "the name of what is there then")

    def test_windows_have_the_numbers_they_had_and_the_one_in_front_is_in_front(self):
        self.dev("wt", "open", "one")
        full = self.full("proj/one")
        self.agent("claude", "a")
        for number in (6, 9):
            self.sh("tmux", "new-window", "-d", "-t", f"={full}:{number}", "-n", f"n{number}", "-c", str(self.wt("one")))
        self.sh("tmux", "kill-window", "-t", f"={full}:0")
        self.sh("tmux", "select-window", "-t", f"={full}:6")
        self.sh("herdr-core", "send", next(iter(self.live())), "block", env=self.hc_env())
        self.certain(1)
        self.wait_for(lambda: len(self.windows()) == 3 and self.windows()[1]["active"], "the windows to be saved")
        self.wait_for(lambda: [one["state"] for one in self.conversations().values()] == ["blocked"], "its state")
        numbers = lambda: self.sh("tmux", "list-windows", "-t", f"={self.full('proj/one')}", "-F", "#{window_index} #{window_active}").stdout.split("\n")[:-1]
        for _ in range(2):
            self.go_down()
            terminal = self.asked()
            terminal.type("\n")
            self.wait_for(lambda: self.has_session("proj/one") and numbers() == ["1 0", "6 1", "9 0"], "the windows")
            self.wait_for(lambda: "restore" not in self.saved() and len(self.live()) == 1, "it to be back")
            self.wait_for(lambda: "proj-claude-one-1, in window 1, waited for your answer when this ended" in terminal.text(), "it to say so")
            self.sh("herdr-core", "send", next(iter(self.live())), "block", env=self.hc_env())
            self.wait_for(lambda: [one["state"] for one in self.conversations().values()] == ["blocked"], "its state")

    def test_the_second_of_two_that_say_yes_hears_that_it_is_back(self):
        self.dev("wt", "open", "one")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.go_down()
        first, second = self.asked(), self.asked()
        first.type("\n")
        self.wait_for(lambda: self.has_session("proj/one") and "restore" not in self.saved() and len(self.panes()) == 2, "it to be back")
        second.type("\n")
        self.wait_for(lambda: "another dev has brought back what proj/one had open meanwhile" in second.text(), "it to say so")
        self.assertEqual(2, len(self.panes()))

    def test_dev_says_above_its_list_that_something_waits_elsewhere(self):
        self.dev("wt", "open", "one")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        other = self.root / "other"
        self.sh("git", "init", "-q", str(other))
        self.assertNotIn("to restore", self.dev("wt", "ls", cwd=self.root))
        self.go_down()
        self.assertNotIn("something to restore", self.dev("wt", "ls", cwd=self.root) + self.dev("wt", "ls", cwd=other))
        self.assertIn("no session is open, but 1 session in your repositories has something to restore; dev -a and dev wt ls -a show which",
                      self.dev(cwd=self.root, ok=False))
        # Above the list of a repository too, which fzf has as its header.
        (self.root / "bin/fzf").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {self.root}/fzf\nexit 130\n')
        (self.root / "bin/fzf").chmod(0o755)
        seen = {}
        for where in (other, self.main):
            self.dev(cwd=where, tty=True)
            seen[where] = (self.root / "fzf").read_text()
            (self.root / "fzf").unlink()
        self.assertIn("1 session in other repositories has something to restore", seen[other])
        self.assertNotIn("in other repositories", seen[self.main])

    def test_what_you_closed_is_told_from_what_was_cut_off(self):
        self.dev("wt", "open", "other")
        for name in ("a1", "b2", "c3", "d4"):
            self.dev("wt", "open", name)
            self.window("mine", session=name)
            self.wait_for(lambda: len(self.windows(name)) == 2, "the window")
        self.dev("wt", "close", "b2")
        self.assertEqual("to restore, closed by you", self.ls()["proj/b2"]["state"])
        self.assertRegex(self.dev("wt", "ls", "-l"), r"to restore: 2 windows, closed by you \d{4}-\d\d-\d\d \d\d:\d\d")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/c3')}")
        self.assertIn("closed by you", self.ls()["proj/c3"]["state"])
        self.wait_for(lambda: self.saved("c3").get("closed"), "that to be kept, also for when this tmux is gone")
        self.go_down()
        said = {name: row["state"] for name, row in self.ls().items() if "to restore" in row["state"]}
        self.assertEqual(["proj/a1", "proj/d4"], [name for name, state in said.items() if "cut off" in state])
        self.assertEqual(["proj/b2", "proj/c3"], [name for name, state in said.items() if "closed by you" in state])
        order = [line for line in self.dev("wt", "ls").splitlines() if "to restore" in line]
        self.assertEqual(["cut off", "cut off", "closed by", "closed by"], [("cut off" if "cut off" in line else "closed by") for line in order])
        self.assertRegex(self.reopen("n\n", "b2"), r"proj/b2 was closed by you \S+ \S+, with this open:")
        self.assertIn("proj/a1 was cut off, with this open by its last change", self.reopen("\n", "a1"))
        # Opened again, it is closed by you no more.
        self.wait_for(lambda: self.has_session("proj/a1") and "restore" not in self.saved("a1") and len(self.windows("a1")) == 2, "it to be back")
        self.go_down()
        self.assertIn("cut off", self.ls()["proj/a1"]["state"])

    def test_an_agent_dev_cannot_bring_back_is_said_to_have_been_there(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        # One in a shell without dev's function for it, as of before dev had one.
        self.window("b", line=f"PATH={self.root}/bin:$PATH opencode -m x/y")
        self.wait_for(lambda: len(self.windows()) == 3 and self.windows()[2]["panes"][0].get("ran"), "the one outside")
        for file in (self.home / ".local/share/dev-cli/conversations").glob("*.json"):  # As when nothing follows it.
            pid = str(agents.returns(next(iter(self.live().values())))["pid"])
            os.kill(int(pid), signal.SIGSTOP)
            self.addCleanup(self.sh, "kill", "-CONT", pid, check=False)
            self.wait_for(lambda: "T" in self.sh("ps", "-o", "stat=", "-p", pid).stdout, "dev to stand still")
            file.unlink()
        self.wait_for(lambda: self.windows()[1]["panes"][0].get("lost") == "claude", "the other")
        self.assertRegex(self.dev("wt", "ls", "-l"), r"opencode  unknown, runs outside herdr-core, so does not come back after a restart until you quit it and "
                                               "start it in a new window")
        self.assertIn("has run since before dev kept conversations, so does not come back after a restart until you quit it", self.dev("wt", "ls", "-l"))
        self.assertRegex(self.sh(sys.executable, str(self.program), "__uncovered").stdout, "dev: agents that cannot come back after a restart: 1 that ran already before dev kept conversations and 1 that dev did not start in herdr-core. Quit")
        said = self.dev("wt", "close", "one", ok=False)
        for part in ("runs outside herdr-core", "has run since before dev kept conversations"):
            self.assertIn(part, said)
        out = self.dev("wt", "close", "-f", "one")
        self.assertIn("2 of its agents dev cannot bring back", out)
        self.assertIn("to restore: 3 windows, 2 agents, closed by you", self.dev("wt", "ls", "-l"))
        said = self.reopen(size=(40, 200))
        for part in ("1 a: a shell: Claude Code was here, which dev cannot bring back, as it had run since before dev kept conversations",
                     "2 b: a shell: OpenCode was here, which dev cannot bring back, as it ran outside herdr-core; its own list has the conversation opencode -m x/y"):
            self.assertIn(part, said)
        self.wait_for(lambda: "Claude Code was here" in self.screens() and "OpenCode was here" in self.screens(), "the panes to say so")
        self.assertIn("claude --resume", self.screens())

    def test_what_waits_comes_to_a_session_that_is_open_and_again_after_that_ended(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        self.dev("wt", "open", "one")
        self.window("later")
        self.wait_for(lambda: len(self.windows()) == 2, "the plain session")
        self.go_down()
        self.reopen()
        self.back(ids)
        self.assertEqual(["", "later", "", "a"], [window[0] for window in self.panes()])

    def test_not_certain_opens_the_agents_own_list_and_names_the_likely_one(self):
        self.dev("wt", "open", "one")
        for name in ("a", "b"):
            self.agent("claude", name)
        self.certain(2)
        [a, b] = [start["own"] for start in self.starts()]
        for t in self.live().values():
            record = self.home / f".claude/sessions/{t['pid']}.json"
            record.write_text(json.dumps({**json.loads(record.read_text()), "parkedJobId": "4de0a4b6"}))
        self.wait_for(lambda: all(one["why"] == "background" for one in self.conversations().values()), "the doubt")
        self.go_down()
        said = self.reopen()
        self.assertEqual(2, said.count("not certain which conversation it was in, so its own list opens; likely"))
        self.wait_for(lambda: self.screens().count("Enter opens Claude Code's own list, y this one, Ctrl-C a shell:") == 2, "the questions")
        self.assertIn(f"Likely it was {a}.", self.screen(f"={self.full('proj/one')}:a"))
        self.assertIn("busy: dev" if sys.platform == "darwin" else "busy: claude asks", self.ls()["proj/one"]["state"])
        self.assertEqual(2, len(self.starts()))
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "Enter")
        self.wait_for(lambda: len(self.starts()) == 3, "the list")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:b", "y", "Enter")
        self.wait_for(lambda: len(self.starts()) == 4, "the likely one")
        self.assertEqual([["--resume"], ["--resume", b]], [start["args"] for start in self.starts()[2:]])
        # In the list nothing was picked, so the doubt stays, with the likely one.
        time.sleep(2)
        self.assertEqual([a, b], [next(one["session"] or one["last"]["session"] for one in self.conversations().values() if one["ref"] == f"dev-claude-{n}")
                                  for n in (1, 2)])

    def test_a_claude_that_runs_on_in_the_background_is_told_of_and_started_no_second_time(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        [first], [terminal] = [start["own"] for start in self.starts()], self.live().values()
        now, job = "11111111-2222-3333-4444-555555555555", "4de0a4b6"
        record = self.home / f".claude/sessions/{terminal['pid']}.json"
        with subprocess.Popen(["claude", "99"], executable=shutil.which("sleep")) as runs, subprocess.Popen(["sleep", "99"]) as other:
            self.addCleanup(other.kill)  # One that has the number of a Claude Code that is gone, where nothing else tells.
            self.write(f".claude/sessions/{other.pid}.json", {"pid": other.pid, "sessionId": "gone", "kind": "bg", "jobId": "0ld", "cwd": str(self.wt("one"))})
            self.addCleanup(runs.kill)
            self.write(f".claude/sessions/{runs.pid}.json", {"pid": runs.pid, "sessionId": now, "kind": "bg", "jobId": job, "name": "the login", "cwd": str(self.wt("one"))})
            self.write(f".claude/jobs/{job}/state.json", {"sessionId": now, "movedFromSessionId": first})
            record.write_text(json.dumps({**json.loads(record.read_text()), "parkedJobId": job}))
            self.wait_for(lambda: [one["why"] for one in self.conversations().values()] == ["background"], "the doubt")
            said = self.dev("wt", "close", "-f", "one")
            self.assertIn("Claude Code runs on in the background", said)
            self.assertIn(f"  claude attach {job}   # the login", said)
            self.assertIn("in the background: 1 claude", self.ls()["proj/one"]["state"])
            self.assertIn(f"  claude attach {job}  the login", self.dev("wt", "ls", "-l"))
            for _ in range(2):  # Before something is said there, and after.
                said = self.reopen(size=(40, 200))
                self.assertIn(f"runs on in Claude Code's background, where claude attach {job} shows it, so it is not started", said)
                self.wait_for(lambda: f"cd {self.wt('one')} && claude attach {job}" in self.screens(), "the command")
                self.write(f".claude/projects/-one/{now}.jsonl", {"type": "user", "message": {"content": "hi"}})
                self.go_down()
            # It would go on in a folder that is not there.
            before = self.git("worktree", "list", "--porcelain").stdout
            for args in (("wt", "rename", "one", "two", "--yes"), ("wt", "rm", "one"), ("wt", "rm", "-D", "one")):
                said = self.dev(*args, ok=False)
                self.assertIn(f"claude attach {job}   # the login: this shows it\nclaude stop {job}  ", said)
                self.assertNotIn("0ld", said)
            self.assertEqual((before, True), (self.git("worktree", "list", "--porcelain").stdout, (self.wt("one") / ".dev").is_dir()))
            runs.kill()
            other.kill()
        self.reopen(size=(40, 200))
        self.wait_for(lambda: "y this one" in self.screens(), "the question")
        self.assertEqual(1, len(self.starts()))

    def test_what_dev_cannot_start_again_is_a_shell_that_says_so(self):
        self.dev("wt", "open", "one")
        self.agent("claude --new-thing", "odd")
        self.start_agent(self.window("other"), kind="grok")
        (self.wt("one") / ".dev/fresh").touch()
        self.agent("claude --model opus", "new")
        (self.wt("one") / "sub").mkdir()
        self.window("lost", self.wt("one") / "sub")
        self.wait_for(lambda: len(self.windows()) == 5 and len(layouts.agents_in(self.windows())) == 3 and self.windows()[4]["panes"][0]["folder"].endswith("sub")
                      and any(one["session"] == "" for one in self.conversations().values()), "all to be saved")
        self.go_down()
        (self.wt("one") / "sub").rmdir()
        said = self.reopen(size=(40, 200))
        for part in ("odd: proj-claude-one-1: it was started with --new-thing, which dev cannot start it with again, so it is not started",
                     "other: proj-grok-one-1: dev cannot tell which conversation grok was in, so it is not started",
                     "new: proj-claude-one-2: nothing was said in it yet: starts anew", "lost: a shell in sub, which is gone: in the worktree's folder"):
            self.assertIn(part, said)
        self.wait_for(lambda: [start["args"] for start in self.starts()[2:]] == [["--model", "opus"]], "the new one")
        self.wait_for(lambda: f"cd {self.wt('one')} && claude --resume {self.starts()[0]['own']}" in self.screens(), "the command")
        self.wait_for(lambda: "sub, where this was, is gone" in self.screens(), "the folder")
        self.assertEqual(1, len(self.live()))

    def test_antigravity_and_opencode_come_back_and_what_became_of_them_after_a_rename(self):
        self.dev("wt", "open", "one")
        self.agent("agy --mode plan", "a")
        self.agent("opencode --agent build --prompt 'a prompt'", "b")
        self.certain(2)
        (self.wt("one") / ".dev/fresh").touch()
        self.agent("opencode", "c")
        self.wait_for(lambda: "" in [one["session"] for one in self.conversations().values()], "the new one")
        self.wait_for(lambda: len(layouts.agents_in(self.windows())) == 3, "all three to be saved")
        ids, [agy, opencode, _] = self.ids(), [start["own"] for start in self.starts()]
        self.assertNotIn("a prompt", json.dumps([self.saved(), self.conversations()]))
        self.go_down()
        said = self.reopen(size=(40, 200))
        self.assertEqual((2, 1), (said.count("goes on with its conversation"), said.count("nothing was said in it yet: starts anew")))
        self.back(ids)
        self.assertEqual([["--no-server", "--conversation", agy, "--mode", "plan"], ["-s", opencode, "--agent", "build"], []],
                         [start["args"] for start in sorted(self.starts()[3:], key=lambda start: (start["kind"], not start["args"]))])
        self.dev("wt", "close", "-f", "one")
        self.dev("wt", "rename", "one", "two")
        said = self.reopen("\n", "two", size=(40, 200))
        self.assertIn(f"Antigravity would have its commands run in {self.wt('one')}, where the worktree was, so it is not started", said)
        self.wait_for(lambda: len(self.starts()) == 8, "both OpenCode")
        summaries = self.home / ".gemini/antigravity-cli/conversation_summaries.db"
        with unittest.mock.patch.object(conversations.Titles, "AGY", summaries.parent):
            self.assertEqual(str(self.wt("one")), conversations.left_behind("agy", agy, self.wt("two"))[0])
            summaries.write_text("no database")
            with self.assertRaises(conversations.Fail):
                conversations.left_behind("agy", agy, self.wt("two"))
        self.assertEqual([("", str(self.wt("two"))), (opencode, str(self.wt("two")))], sorted((one["own"], one["works"]) for one in self.starts()[6:]))

    def test_antigravity_that_another_has_open_is_not_started_and_its_list_opens_when_it_is_not_certain(self):
        self.dev("wt", "open", "one")
        self.agent("agy --sandbox", "a")
        self.certain(1)
        [own] = [start["own"] for start in self.starts()]
        self.go_down()
        with (self.home / f".gemini/antigravity-cli/presence/{own}.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("its conversation is open in another Antigravity, so it is not started", self.reopen(size=(40, 200)))
            self.wait_for(lambda: "its conversation is open in" in self.screens(), "it to say so")
        [entry] = self.conversations().values()
        file = self.home / f".local/share/dev-cli/conversations/{entry['id']}.json"
        file.write_text(json.dumps({**entry, "session": None, "why": "elsewhere", "last": {"session": own, "time": ""}}))
        self.go_down()
        self.reopen()
        self.wait_for(lambda: "Enter opens Antigravity's own list, y this one" in self.screens(), "the question")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "Enter")
        self.wait_for(lambda: [start["args"] for start in self.starts()[1:]] == [["--no-server", "--sandbox", "agentview"]], "the list")

    def test_a_pane_is_on_its_agent_soon_whatever_your_files_start_and_should_the_first_try_fail(self):
        self.dev("wt", "open", "one")
        self.agent("claude --model opus")
        self.certain(1)
        ids = self.ids()
        with (self.home / ".profile").open("a") as profile:
            profile.write("sleep 97 &\n")  # Which holds what the shell prints to.
        self.addCleanup(self.sh, "pkill", "-f", "^sleep 97$", check=False)
        core = self.root / "bin/herdr-core"
        real = core.resolve()
        core.unlink()
        core.write_text(f"""#!/bin/sh
if [ "$1" = attach ] && [ ! -e '{self.root}/failed' ]; then touch '{self.root}/failed'; exit 1; fi
exec '{real}' "$@"
""")
        core.chmod(0o755)
        self.sh("tmux", "kill-server")
        begun = time.monotonic()
        self.reopen()
        self.wait_for(lambda: self.sh("pgrep", "-f", f"{real} attach", check=False).stdout, "the pane")
        self.assertLess(time.monotonic() - begun, 12)
        self.assertTrue((self.root / "failed").exists())
        self.go_down()
        self.reopen()
        self.back(ids)

    def shown_by_two(self):
        """Wait until two panes are on agents, and else say what there is instead."""
        def on():
            """The parents of what shows an agent. One whose pane went with a killed tmux can be left, stopped, and has none but 1."""
            lines = self.sh("ps", "-A", "-ww", "-o", "ppid=,command=").stdout.splitlines()
            return [line.split()[0] for line in lines if f"{self.root}/bin/herdr-core attach" in line and line.split()[0] != "1"]
        try:
            self.wait_for(lambda: len(on()) == 2, "their panes")
        except AssertionError as error:
            raise AssertionError(f"{error}\n" + self.sh("ps", "-A", "-ww", "-o", "pid,ppid,pgid,stat,etime,command", check=False).stdout
                                 + "\n".join(f"-- {window}\n{self.screen(window)}" for window in self.sh(
                                     "tmux", "list-panes", "-s", "-t", f"={self.full('proj/one')}", "-F", "#{pane_id}", check=False).stdout.split())) from None

    def test_what_runs_still_keeps_its_options_for_the_times_after(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / "sub/.dev").mkdir(parents=True)
        for line in ("codex -s read-only", "claude --model opus"):
            self.agent(line)
        self.certain(2)
        ids, options = self.ids(), {"codex": ["-s", "read-only"], "claude": ["--model", "opus"]}
        for _ in range(2):
            self.sh("tmux", "kill-server")
            self.reopen()
            self.back(ids)
            self.certain(2)
            time.sleep(1.5)
            self.assertEqual(options, {one["kind"]: one["args"] for one in self.conversations().values()})
        self.assertEqual(2, len(self.starts()))
        self.go_down()
        self.reopen()
        self.back(ids)
        for start in self.starts()[2:]:
            self.assertEqual(options[start["kind"]], start["args"][-2:])
        self.certain(2)
        self.sh("tmux", "kill-server")
        self.reopen()
        self.back(ids)
        self.shown_by_two()
        self.dev("wt", "rename", "one", "two", "--yes")
        self.wait_for(lambda: len(self.starts()) == 6 and self.ids() == ids, "both to start again")
        for start in self.starts()[4:]:
            self.assertEqual(options[start["kind"]], start["args"][-2:])

    def test_a_list_in_which_you_picked_nothing_is_not_taken_for_a_new_conversation(self):
        self.dev("wt", "open", "one")
        for line in ("agy --sandbox", "opencode --agent build"):
            self.agent(line, line.partition(" ")[0])
        self.certain(2)
        own = {start["kind"]: start["own"] for start in self.starts()}
        self.go_down()
        for file in (self.home / ".local/share/dev-cli/conversations").glob("*.json"):
            entry = json.loads(file.read_text())
            file.write_text(json.dumps({**entry, "session": None, "why": "lost", "last": {"session": entry["session"], "time": ""}}))
        for number in (1, 2):
            (self.wt("one") / ".dev/fresh").touch()  # So OpenCode shows none either.
            self.assertEqual(2, self.reopen(size=(40, 200)).count("not certain which conversation it was in"))
            self.wait_for(lambda: self.screens().count("Enter opens") == 2, "the questions")
            said = self.dev("wt", "ls")
            self.assertRegex(said, "busy: dev" if sys.platform == "darwin" else "(agy|opencode) asks")
            self.assertNotIn("python", said)
            for kind in own:
                self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:{kind}", "Enter")
            self.wait_for(lambda: len(self.starts()) == 2 + 2 * number, "both lists")
            time.sleep(2.5)
            self.assertEqual({kind: (None, "list", one) for kind, one in own.items()},
                             {one["kind"]: (one["session"], one["why"], (one["last"] or {}).get("session")) for one in self.conversations().values()})
            self.go_down()

    def test_an_agent_that_ends_as_if_quit_while_all_goes_down_comes_back(self):
        self.dev("wt", "open", "one")
        for kind in ("agy", "opencode"):
            self.agent(kind, kind)
        self.certain(2)
        ids, status = self.ids(), self.hc_said("server.status")
        for terminal in self.hc_live():
            os.kill(terminal["pid"], signal.SIGTERM)
        self.wait_for(lambda: all(one["ended"] for one in self.conversations().values()), "both to have ended")
        self.assertEqual({0}, {one["ended"]["exit_code"] for one in self.conversations().values()})
        for one in (status, *status["holders"]):
            os.kill(one["pid"], signal.SIGTERM)
        self.go_down()
        time.sleep(6)
        self.assertEqual(2, self.reopen(size=(40, 200)).count("goes on with its conversation"))
        self.back(ids)

    def test_the_first_window_can_have_any_folder_and_the_session_stays_the_worktrees(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / "sub").mkdir()
        self.window("later")
        for folder in (self.wt("one") / "sub", self.main, self.wt("one") / "gone"):
            folder.mkdir(exist_ok=True)
            first = self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/one')}", "-F", "#{pane_id}").stdout.split()[0]
            self.sh("tmux", "send-keys", "-t", first, f"cd {folder}", "Enter")
            self.wait_for(lambda: self.windows() and self.windows()[0]["panes"][0]["folder"] == str(folder) and len(self.windows()) == 2, "it to be saved")
            for _ in range(2):
                self.go_down()
                if folder.name == "gone" and folder.exists():
                    folder.rmdir()
                at = str(folder if folder.exists() else self.wt("one"))
                self.reopen()
                self.wait_for(lambda: self.full("proj/one") and "restore" not in self.saved() and self.windows() and self.panes()[0][4] == [(at, "1")],
                              f"it in {at}")
                self.assertEqual(str(self.wt("one")), self.sh("tmux", "display-message", "-p", "-t", f"={self.full('proj/one')}:", "#{session_path}").stdout.strip())
                self.assertFalse((self.main / ".git/dev-session").exists())

    def test_a_shell_brought_back_ends_what_writes_to_a_closed_pipe(self):
        self.dev("wt", "open", "one")
        self.window("mine", line="python3 -c 'import time; time.sleep(99)' $(printf '\\033[31m')")
        self.wait_for(lambda: len(self.windows()) == 2 and self.windows()[1]["panes"][0].get("ran"), "the window")
        self.go_down()
        self.reopen()
        self.wait_for(lambda: self.full("proj/one") and len(self.panes()) == 2 and "restore" not in self.saved(), "it")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:mine", "sh -c 'trap - PIPE; kill -PIPE $$; echo ignored' ; echo ended $?", "Enter")
        self.wait_for(lambda: re.search(r"ended \d+", self.screens()), "the answer")
        self.assertNotRegex(self.screens(), "(?m)^ignored")
        # The escape is spelled out, by dev or, on macOS, by ps before it, and is none for the terminal, which would turn red.
        self.assertRegex(self.screens(), r"(\\x1b|\^\[)\[31m")
        self.assertNotIn("\033[31m", self.sh("tmux", "capture-pane", "-p", "-e", "-t", f"={self.full('proj/one')}:mine").stdout)

    def test_what_came_back_is_renamed_and_comes_back_again_as_any_other(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / "sub/.dev").mkdir(parents=True)
        self.agent("claude --model opus", "a")
        self.agent("codex -C sub -s read-only", "b")
        self.certain(2)
        ids, own = self.ids(), {start["kind"]: start["own"] for start in self.starts()}
        self.go_down()
        self.reopen()
        self.back(ids)
        self.dev("wt", "rename", "one", "two", "--yes")
        self.wait_for(lambda: len(self.starts()) == 6 and self.ids() == ids, "both to start again")
        self.wait_for(lambda: {*layouts.agents_in(self.windows("two"))} == {*ids.values()}, "both to be saved")
        self.wait_for(lambda: all(one["session"] for one in self.conversations().values()), "both to be certain again")
        self.go_down()
        self.reopen("\n", "two")
        self.back(ids)
        for start in self.starts()[4:]:
            self.assertEqual((own[start["kind"]], str(self.wt("two") / ("sub" if start["kind"] == "codex" else ""))), (start["own"], start["cwd"]))

    def test_a_conversation_goes_on_in_one_place(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.agent("codex", "b")
        self.certain(2)
        ids, [claude, codex] = self.ids(), [start["own"] for start in self.starts()]
        self.go_down()
        # Two dev at once.
        terminals = [self.asked(), self.asked()]
        for terminal in terminals:
            terminal.type("\n")
        self.back(ids)
        self.wait_for(lambda: len(self.sh("tmux", "list-clients").stdout.splitlines()) == 2, "both in the session")
        self.assertEqual((3, 4), (len(self.panes()), len(self.starts())))
        self.go_down()
        # One that you started by hand, outside dev: Claude Code notes its process, and Codex holds its lock.
        hand = Terminal(self, str(self.root / "bin/claude"), "--resume", claude, cwd=self.wt("one"))
        with (self.home / f".codex/thread-writer-locks/{codex}.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.wait_for(lambda: len(self.starts()) == 5, "the one by hand")
            said = self.reopen(size=(40, 200))
            self.assertIn(f"its conversation is open in another Claude Code, process {hand.pid}, so it is not started", said)
            self.assertIn("its conversation is open in another Codex, so it is not started", said)
            self.wait_for(lambda: self.screens().count("its conversation is open in") == 2, "both to say so")
        self.assertEqual((5, {}), (len(self.starts()), self.live()))

    def test_two_that_had_one_conversation_do_not_both_go_on_with_it(self):
        self.dev("wt", "open", "one")
        for name in "ab":
            self.agent("claude", name)
        self.certain(2)
        first, second = sorted(self.conversations().values(), key=lambda one: one["ref"])
        file = self.home / f".local/share/dev-cli/conversations/{second['id']}.json"
        self.go_down()
        file.write_text(json.dumps({**second, "session": first["session"]}))
        self.assertIn("its conversation is open in another one of these, so it is not started", self.reopen(size=(40, 200)))
        self.wait_for(lambda: len(self.starts()) == 3 and "its conversation is open in" in self.screens(), "one of them")
        # Nor when the other came between the look at who has it open and the start.
        late = self.root / "late.py"
        late.write_text(f"import sys\nsys.path.insert(0, {str(DEV.parent)!r})\nfrom pathlib import Path\nfrom cli import restore\n"
                        f"from common.runtime import Fail\nrestore.open_in = lambda *_: ''\n"
                        f"try: restore.agent_back({second['id']!r}, Path({str(self.wt('one'))!r}))\nexcept Fail as error: print(error)\n")
        self.wait_for(lambda: [own for own in self.ids().values() if self.conversations()[own]["session"] and not self.conversations()[own]["ended"]],
                      "the first")
        [other] = {first["id"], second["id"]} - {*self.ids().values()}
        late.write_text(late.read_text().replace(second["id"], other))
        self.window("late", line=f"export PATH={self.root}/bin:$PATH; {sys.executable} {late}")
        self.wait_for(lambda: "was not started: its conversation is open in" in self.screens(), "it to be refused")
        self.assertEqual((3, 1), (len(self.starts()), len(self.live())))

    def test_one_dev_at_a_time_brings_back_and_what_came_already_is_as_it_is_now(self):
        self.dev("wt", "open", "one")
        self.window("mine", line="sleep 1234")
        self.wait_for(lambda: len(self.windows()) == 2 and self.windows()[1]["panes"][0].get("ran"), "the program")
        self.go_down()
        with (self.home / ".local/share/dev-cli/locks/restore").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.reopen()
            time.sleep(1.5)
            self.assertIsNone(self.full("proj/one"))
        self.wait_for(lambda: self.full("proj/one") and "restore" not in self.saved() and len(self.windows()) == 2, "it to go on")
        folder, mark = str(self.wt("one")), "abcdabcd"
        one = {"name": "mine", "layout": "", "active": True, "zoomed": False}
        with unittest.mock.patch.object(layouts, "read", lambda _: {"open": {str(self.root / "gone"): {
                "server": "1-1", "session": "$1", "time": "", "loose": [], "folder": folder, "windows": [{**one, "panes": [{"pane": "%1", "folder": folder, "active": True, "back": f"{mark}.0.0", "ran": ["since"]}]}]}},
                "restore": {"mark": mark, "time": "", "folder": folder, "windows": [{**one, "panes": [{"folder": folder, "active": True, "ran": ["before"]}]}]}}):
            self.assertEqual([["since"]], [pane["ran"] for window in layouts.pending(self.wt("one"), False)["windows"] for pane in window["panes"]])

    def test_the_pane_you_were_in_is_known_still_when_all_ended_before_dev_had_chosen_it_again(self):
        self.dev("wt", "open", "one")
        folder, mark = str(self.wt("one")), "abcdabcd"
        window = lambda chosen, **more: {"name": "mine", "layout": "", "active": True, "zoomed": False, "panes": [
            {"folder": folder, "active": at == chosen, **{key: value(at) for key, value in more.items()}} for at in range(2)]}
        with unittest.mock.patch.object(layouts, "read", lambda _: {"open": {str(self.root / "gone"): {
                "server": "1-1", "session": "$1", "time": "", "loose": [], "folder": folder,
                "windows": [window(0, pane=lambda at: f"%{at}", back=lambda at: f"{mark}.0.{at}")]}},
                "restore": {"mark": mark, "time": "", "folder": folder, "windows": [window(1)]}}):
            self.assertEqual([[False, True]], [[pane["active"] for pane in one["panes"]] for one in layouts.pending(self.wt("one"), False)["windows"]])

    def test_killed_anywhere_the_same_command_brings_the_rest_back_once(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        many = self.window("many", line="sleep 1234")
        self.sh("tmux", "split-window", "-t", many, "-c", str(self.main))
        self.certain(1)
        self.wait_for(lambda: len(self.windows()) == 3 and self.windows()[2]["panes"][0].get("ran"), "the program")
        before, ids = self.panes(), self.ids()
        # Kills dev before the nth command it gives tmux, or file it puts in place, once it was answered.
        killed = self.root / "killed.py"
        killed.write_text("import os, runpy, sys\nleft = int(sys.argv[1])\nsys.argv = sys.argv[2:]\n"
                          "def count(event, args):\n    global left\n"
                          "    if event == 'os.rename' or event == 'subprocess.Popen' and {*map(str, args[1])} & {'new-session', 'new-window',"
                          " 'split-window', 'select-layout', 'select-pane', 'select-window'}:\n"
                          "        left -= 1\n        if left < 0: os._exit(9)\n"
                          "sys.addaudithook(count)\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
        for alone in (False, True):
            for left in range(0, 9, 1 + alone * 3):
                with self.subTest(left=left, alone=alone):
                    self.go_down()
                    terminal = Terminal(self, sys.executable, str(killed), str(left), str(DEV), "wt", "open", "one")
                    self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
                    terminal.type("\n")
                    if left < 8:
                        self.assertEqual(9, os.waitstatus_to_exitcode(os.waitpid(terminal.pid, 0)[1]))
                    if not alone and self.sh("tmux", "list-sessions", check=False).returncode == 0:
                        self.go_down()  # And all else soon after.
                    if self.saved().get("restore") or not self.full("proj/one"):
                        self.reopen()
                    self.back(ids)
                    self.assertEqual(before, self.panes())
        self.assertEqual({self.starts()[0]["own"]}, {start["own"] for start in self.starts()})

    def test_a_restore_that_is_not_done_keeps_what_comes_last(self):
        self.dev("wt", "open", "one")
        pane = lambda at, **more: {"pane": f"%{at}", "folder": str(self.wt("one")), "active": not at, **more}
        window = lambda *panes, **more: {"name": "", "layout": "", "active": False, "zoomed": False, "panes": [*panes], **more}
        self.sh("tmux", "kill-server")
        time.sleep(layouts.EVERY + 1)
        with layouts.changed(self.wt("one")) as saved:
            [state] = saved["open"].values()
            state.update(windows=[window(pane(0, back="ab.0.0"), active=True), window(
                pane(0, back="ab.1.0"), pane(1, back="ab.1.1"), layout="0000,made")])
            saved.update(restore={
                    "mark": "ab", "time": "", "folder": str(self.wt("one")), "windows": [
                        window(pane(0)), window(pane(0), pane(1), active=True, zoomed=True, layout="0000,saved")]})
        waits = layouts.pending(self.wt("one"), False)["windows"]
        self.assertEqual([("", False, False), ("0000,saved", True, True)], [(one["layout"], one["active"], one["zoomed"]) for one in waits])

    def test_what_is_kept_goes_with_the_worktree(self):
        self.dev("wt", "open", "one")
        self.window("mine", line="sleep 1234")
        self.agent("claude", "a")
        self.certain(1)
        self.wait_for(lambda: len(self.windows()) == 3 and self.windows()[1]["panes"][0].get("ran"), "the program")
        self.dev("wt", "close", "-f", "one")
        self.dev("wt", "rename", "one", "two")
        self.assertEqual(["proj/two"], [one["worktree"] for one in self.conversations().values()])
        self.assertIn("to restore: 3 windows, 1 agent", self.dev("wt", "ls", "-l"))
        self.reopen("\n", "two")
        self.wait_for(lambda: len(self.starts()) == 2, "the agent")
        self.assertEqual((str(self.wt("two")), ["--resume", self.starts()[0]["own"]]), (self.starts()[1]["cwd"], self.starts()[1]["args"]))
        self.assertEqual({str(self.wt("two"))}, {folder for window in self.panes("two") for folder, _ in window[4]})
        self.wait_for(lambda: "restore" not in self.saved("two"), "nothing to wait")
        self.dev("wt", "close", "-f", "two")
        self.dev("wt", "rm", "two")
        self.assertEqual(({}, []), (self.conversations(), [*self.main.glob(".git/worktrees/*/dev-session")]))
        self.dev("wt", "open", "two")
        self.assertEqual((1, {}), (len(self.panes("two")), self.saved("two").get("restore", {})))

    def test_the_main_checkouts_goes_with_dev_name(self):
        self.dev("wt", "open", "main")
        self.sh("tmux", "new-window", "-t", f"={self.full('proj')}:", "-n", "mine", "-c", str(self.main))
        file = self.main / ".git/dev-session"
        self.wait_for(lambda: file.exists() and len(next(iter(json.loads(file.read_text())["open"].values()))["windows"]) == 2, "it to be saved")
        self.dev("wt", "close", "main")
        self.dev("repo", "name", "other")
        self.assertIn("other was closed by you", self.reopen("\n", "main"))
        self.wait_for(lambda: self.full("other") and "restore" not in json.loads(file.read_text()), "it to be back")
        self.assertEqual(2, len(self.sh("tmux", "list-windows", "-t", f"={self.full('other')}").stdout.splitlines()))


if __name__ == "__main__":
    unittest.main()


class ElsewhereTests(RestoreCase):
    """What is open in another tmux server, and what another dev did meanwhile."""

    @contextlib.contextmanager
    def server(self, which):
        """tmux, for the test and for dev, is the server which during the block."""
        env, self.env = self.env, {**self.env, "PATH": f"{self.root / which}:{self.env['PATH']}"}
        try:
            yield
        finally:
            self.env = env

    def another(self, which="other"):
        """Have a second tmux server to be had by server(which)."""
        (self.root / which).mkdir()
        tmux = self.root / which / "tmux"
        tmux.write_text((self.root / "bin/tmux").read_text().replace("tmux.sock", f"{which}.sock"))
        tmux.chmod(0o755)
        self.addCleanup(self.sh, str(tmux), "kill-server", check=False)

    def test_what_is_open_in_another_tmux_server_is_no_session_of_before(self):
        self.another()
        self.dev("wt", "open", "one")
        self.window("first")
        ref = self.agent("claude", "a")
        self.certain(1)
        names = lambda: sorted(sorted(window["name"] for window in state["windows"]) for state in self.saved().get("open", {}).values())
        self.wait_for(lambda: names() == [["", "a", "first"]], "the first")
        with self.server("other"):
            self.assertNotIn("open before", self.dev("wt", "open", "one"))
            self.window("second")
            self.wait_for(lambda: len(names()) == 2, "both to be saved")
        for n in range(3):  # Each writes, one after the other.
            self.window(f"first{n}")
            with self.server("other"):
                self.window(f"second{n}")
            time.sleep(layouts.EVERY + 0.5)
        both = [["", "a", "first", "first0", "first1", "first2"], ["", "second", "second0", "second1", "second2"]]
        self.wait_for(lambda: names() == both, "both as they are")
        self.assertNotIn("restore", self.saved())
        self.assertEqual([[], []], [state["loose"] for state in self.saved()["open"].values()])
        self.assertNotIn("to restore", self.dev("wt", "ls"))
        self.sh("tmux", "kill-server")
        with self.server("other"):  # The one that goes on shows what the ended one had, and gets it.
            self.wait_for(lambda: "to restore: 6 windows, 1 agent" in self.dev("wt", "ls", "-l"), "it to be offered")
            said = self.reopen()
            self.assertIn("first2", said)
            self.assertNotIn("second", said)
            self.wait_for(lambda: len(self.panes()) == 11, "all of both")
            self.assertEqual([ref], [*self.live()])
            self.wait_for(lambda: "restore" not in self.saved() and len(names()) == 1, "nothing to wait")
        self.assertNotIn("open before", self.dev("wt", "open", "one"))

    def meanwhile(self, *args):
        """dev wt open one on a terminal that is asked, answered yes only after dev with these args ran elsewhere; what it said."""
        self.dev("wt", "open", "one")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.go_down_quietly()
        terminal = self.asked()
        self.dev(*args)
        terminal.type("\n")
        return terminal

    def go_down_quietly(self):
        self.sh("tmux", "kill-server")
        self.wait_for(lambda: self.sh("tmux", "list-sessions", check=False).returncode, "tmux to be gone")

    def test_a_worktree_renamed_or_removed_while_you_were_asked_is_not_made_again(self):
        terminal = self.meanwhile("wt", "rename", "one", "two", "--yes")
        self.wait_for(lambda: "was renamed meanwhile, to two" in terminal.text(), "it to say so")
        self.assertFalse(self.wt("one").exists() or self.branch_exists("one"))
        terminal = self.asked("two")
        self.dev("wt", "rm", "two")
        terminal.type("\n")
        self.wait_for(lambda: "was removed meanwhile" in terminal.text(), "it to say so")
        self.assertFalse(self.wt("two").exists() or self.branch_exists("two"))

    def test_a_yes_after_a_no_elsewhere_is_told_that_nothing_waits_any_more(self):
        self.dev("wt", "open", "one")
        self.window("mine")
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.go_down_quietly()
        late = self.asked()
        self.reopen("n\n")
        self.wait_for(lambda: self.full("proj/one") and "restore" not in self.saved(), "the no")
        late.type("\n")
        self.wait_for(lambda: "another dev was told not to bring back" in late.text(), "it to say so")

    def test_a_worktree_on_a_disk_that_is_not_there_is_left_alone(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        self.go_down()
        root = self.home / ".local/share/dev-cli/worktrees"
        away, had = root.with_name("away"), {f.name: f.read_bytes() for f in (self.main / ".git/worktrees/one").iterdir() if f.is_file()}
        kept = self.conversations()
        for unmounted in ("folder", "link"):
            root.rename(away)
            if unmounted == "link":
                root.symlink_to("/nowhere")
            for args in (["wt", "open", "one"], ["wt", "rm", "one"]):
                self.assertIn("a disk that is not mounted", self.dev(*args, ok=False))
            self.assertEqual(had, {f.name: f.read_bytes() for f in (self.main / ".git/worktrees/one").iterdir() if f.is_file()})
            self.assertEqual(kept, self.conversations())
            root.is_symlink() and root.unlink()
            away.rename(root)
        self.reopen()
        self.wait_for(lambda: len(self.live()) == 1, "the agent")

    def test_what_a_folder_deleted_by_hand_had_open_waits_still(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        [own] = self.ids().values()
        self.go_down()
        shutil.rmtree(self.wt("one"))
        self.assertIn("2 windows, 1 agent open before, which wait", self.dev("wt", "open", "one"))
        self.reopen()
        self.wait_for(lambda: [*self.ids().values()] == [own], "the agent")

    def test_only_a_name_you_gave_is_one(self):
        (self.home / ".tmux.conf").write_text("set -g automatic-rename off\n")
        self.dev("wt", "open", "one")
        self.sh("tmux", "set-option", "-g", "automatic-rename", "off")  # As the server of the test may have read no file.
        self.window()
        self.wait_for(lambda: len(self.windows()) == 2, "the window")
        self.assertEqual(["", ""], [window["name"] for window in self.windows()])
        self.go_down_quietly()
        self.assertNotIn("open before", self.dev("wt", "open", "one"))
        self.sh("tmux", "set-option", "-g", "automatic-rename", "off")
        self.window("given")
        self.sh("tmux", "rename-window", "-t", self.window(), "typed")
        self.wait_for(lambda: [window["name"] for window in self.windows()] == ["", "given", "typed"], "the names")

    def test_a_note_of_a_dev_rename_that_was_killed_starts_no_agent_you_quit(self):
        self.dev("wt", "open", "one")
        ref = self.agent("claude", "a")
        self.certain(1)
        [own], [session] = self.ids().values(), [one["session"] for one in self.conversations().values()]
        file = conversations.notes_of(self.wt("one"))

        def quit_():
            [(name, pane)] = [(name, t["labels"]["dev.pane"]) for name, t in self.live().items()]
            self.wait_for(lambda: self.sh("pgrep", "-f", f"herdr-core attach {name}$", check=False).stdout, "its pane to be on it")
            time.sleep(1)
            self.sh("tmux", "send-keys", "-t", pane, "C-d")
            self.wait_for(lambda: not self.live(), "it to end")
            time.sleep(3)
            self.assertEqual({}, self.live())
            self.assertEqual({}, json.loads(file.read_text()).get("agents", {}))
        file.write_text(json.dumps({"agents": {own: session}}))  # It was killed once it had ended the agent, and then all went down.
        self.go_down()
        self.reopen()
        self.back({ref: own})
        quit_()
        self.agent("claude", "b")
        [own] = self.ids().values()
        file.write_text(json.dumps({"agents": {own: session}}))  # It was killed before it ended this one.
        quit_()

    def test_what_dev_close_ended_stays_while_herdr_core_goes_on(self):
        self.dev("wt", "open", "two")
        self.start_agent(f"={self.full('proj/two')}:")
        self.dev("wt", "open", "one")
        for kind in ("claude", "codex", "agy", "opencode"):
            self.agent(kind, kind)
        self.wait_for(lambda: len(self.conversations()) == 5, "the conversations")
        had = {own for own, one in self.conversations().items() if one["worktree"] == "proj/one"}
        self.dev("wt", "close", "-f", "one")
        time.sleep(10)
        self.assertEqual(set(), had - {*self.conversations()})
        self.assertIn("4 agents", self.dev("wt", "ls", "-l"))

    def test_an_agent_from_before_conversations_were_kept_is_said_not_to_come_back(self):
        self.dev("wt", "open", "one")
        name = self.agent("claude", "a")
        self.certain(1)
        self.assertNotIn("does not come back", self.dev("wt", "ls", "-l"))
        self.assertEqual("", self.dev("__uncovered"))
        for file in (self.home / ".local/share/dev-cli/conversations").glob("*.json"):  # As when nothing follows it.
            pid = str(agents.returns(next(iter(self.live().values())))["pid"])
            os.kill(int(pid), signal.SIGSTOP)
            self.addCleanup(self.sh, "kill", "-CONT", pid, check=False)
            self.wait_for(lambda: "T" in self.sh("ps", "-o", "stat=", "-p", pid).stdout, "dev to stand still")
            file.unlink()
        self.assertIn("idle, has run since before dev kept conversations, so does not come back after a restart until you quit it", self.dev("wt", "ls", "-l"))
        self.assertIn(name, self.live())
        said = self.sh(sys.executable, str(self.program.with_name("dev-install")), "--copies").stdout
        self.assertIn("dev: agents that cannot come back after a restart: 1 that ran already before dev kept conversations. Quit each", said)


class LeftoverTests(RestoreCase):
    """What a restore meets where folders, conversations and servers are not as they were."""

    def kept(self, **more):
        """Have the file of the one agent say more; what it has then."""
        [file] = (self.home / ".local/share/dev-cli/conversations").glob("*.json")
        entry = {**json.loads(file.read_text()), **more}
        file.write_text(json.dumps(entry))
        return entry

    def rows(self, change, *given):
        with contextlib.closing(sqlite3.connect(self.home / ".local/share/opencode/opencode.db")) as db, db:
            return db.execute(change, given).fetchall()

    def test_a_likely_antigravity_of_before_a_rename_is_not_offered(self):
        self.dev("wt", "open", "one")
        self.agent("agy --sandbox", "a")
        self.certain(1)
        [own] = [start["own"] for start in self.starts()]
        self.go_down()
        self.kept(session=None, why="lost", last={"session": own, "time": ""})
        self.dev("wt", "rename", "one", "two")
        self.reopen("\n", "two", size=(40, 200))
        self.wait_for(lambda: "Enter opens Antigravity's own list" in self.screens("two"), "the question")
        said = self.screens("two")
        self.assertIn(f"would have its commands run in {self.wt('one')}, where the worktree was", said)
        self.assertIn(f"--conversation {own}", said)
        self.assertNotIn("y this one", said)

    def test_an_opencode_session_that_is_gone_is_not_taken_for_nothing_said(self):
        self.dev("wt", "open", "one")
        self.agent("opencode", "a")
        self.certain(1)
        [own] = [start["own"] for start in self.starts()]
        self.go_down()
        self.rows("DELETE FROM session WHERE id = ?", own)
        (self.wt("one") / ".dev/fresh").touch()
        self.reopen(size=(40, 200))
        self.wait_for(lambda: "Enter opens OpenCode" in self.screens(), "the question")
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "Enter")
        self.wait_for(lambda: len(self.starts()) == 2, "it to start")
        time.sleep(3)
        [entry] = self.conversations().values()
        self.assertEqual((None, own), (entry["session"], (entry["last"] or {}).get("session")))

    def test_an_opencode_that_was_started_outside_a_repository_comes_back(self):
        (self.home / "plain/.dev").mkdir(parents=True)
        self.dev("wt", "open", "one")
        self.agent("opencode", "a", folder=self.home / "plain")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        self.reopen(size=(40, 200))
        self.back(ids)
        self.assertEqual(str(self.home / "plain"), self.starts()[-1]["works"])

    def test_opencode_whose_folder_is_gone_goes_on_in_the_worktrees_and_its_agents_in_theirs(self):
        self.dev("wt", "open", "one")
        for name in ("sub", "other"):
            (self.wt("one") / name / ".dev").mkdir(parents=True)
        self.agent("opencode", "a", folder=self.wt("one") / "sub")
        self.certain(1)
        [own], ids = [start["own"] for start in self.starts()], self.ids()
        self.rows("INSERT INTO session VALUES ('ses_child', 'A look', ?, ?, 7)", str(self.wt("one") / "other"), own)
        self.go_down()
        shutil.rmtree(self.wt("one") / "sub")
        self.dev("wt", "rename", "one", "two")
        self.reopen("\n", "two", size=(40, 200))
        self.wait_for(lambda: self.ids() == ids or "By hand" in self.screens("two"), "it")
        self.assertEqual({own: str(self.wt("two")), "ses_child": str(self.wt("two") / "other")}, dict(self.rows("SELECT id, directory FROM session")),
                         self.screens("two"))
        self.wait_for(lambda: self.ids() == ids, "it to come back")

    def test_a_pane_brought_back_has_the_new_folder_after_a_rename(self):
        self.dev("wt", "open", "one")
        (self.wt("one") / "sub/.dev").mkdir(parents=True)
        self.agent("claude", "a", folder=self.wt("one") / "sub")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        self.reopen()
        self.back(ids)
        self.dev("wt", "rename", "one", "two", "--yes")
        self.wait_for(lambda: len(self.starts()) == 3, "it to start again")
        time.sleep(layouts.EVERY + 1)
        self.assertEqual(str(self.wt("two") / "sub"), self.windows("two")[1]["panes"][0]["folder"])

    def test_what_was_open_is_not_lost_when_the_worktree_cannot_be_made_again(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        shutil.rmtree(self.wt("one"))
        git = self.root / "bin/git"
        git.write_text(f"""#!/bin/sh
case " $* " in *" worktree add "*) echo no room >&2; exit 1;; esac
exec {shutil.which("git")} "$@"
""")
        git.chmod(0o755)
        self.assertIn("no room", self.dev("wt", "open", "one", ok=False))
        git.unlink()
        self.assertIn("2 windows, 1 agent open before, which wait", self.dev("wt", "open", "one"))
        self.reopen()
        self.back(ids)
        self.assertEqual([], [*(self.main / ".git").glob("dev-kept-*")])

    def test_what_is_kept_of_a_deleted_worktree_goes_to_that_one_alone(self):
        kept = self.main / ".git/dev-kept-feat_x"
        window = {"name": "mine", "layout": "", "active": True, "zoomed": False, "panes": [{"folder": "", "active": True}]}

        def keep(branch):
            kept.mkdir()
            (kept / "of").write_text(json.dumps({"branch": branch}))
            (kept / "dev-session").write_text(json.dumps({"restore": {"mark": "0" * 8, "time": "", "folder": "/", "windows": [window]}}))

        keep("feat_x")  # Another whose folder has the same name.
        self.assertNotIn("open before", self.dev("wt", "open", "feat/x"))
        self.assertFalse(kept.exists())
        # dev was stopped once it had made the worktree.
        self.dev("wt", "close", "feat/x")
        keep("feat/x")
        time.sleep(layouts.EVERY + 1)  # For dev __keep to be done.
        (self.main / ".git/worktrees/feat_x/dev-session").unlink(missing_ok=True)
        self.assertIn("1 window open before, which wait", self.dev("wt", "open", "feat/x"))
        self.assertFalse(kept.exists())
        # The branch is another since.
        self.dev("wt", "close", "feat/x")
        self.dev("wt", "rm", "-D", "feat/x")
        keep("feat/x")
        self.assertNotIn("open before", self.dev("wt", "open", "feat/x"))
        self.assertFalse(kept.exists())

    def test_a_deleted_worktree_that_is_made_again_asks_for_what_it_had_at_once(self):
        self.dev("wt", "open", "feat/x")
        ref = self.agent("claude", "a", session="feat_x")
        self.certain(1, "feat_x")
        ids = self.ids()
        for close in (False, True):
            archive = self.home / ".local/share/dev-cli/archive/proj/feat_x/20260101-000000"
            archive.mkdir(parents=True)
            (archive / ".branch").write_text("feat/x")
            shutil.rmtree(self.wt("feat_x"))
            if close:
                self.dev("wt", "close", "-f", "feat/x")
                self.wait_for(lambda: not self.live(), "the agent to end")
            else:
                self.go_down()
            self.reopen("\n", "feat/x")
            self.back(ids)
            self.assertEqual([ref], [*self.live()])
            self.assertIn(f"dev: restored .dev/ from {archive}\n", self.screens("feat_x"))
            self.certain(1, "feat_x")
        # Without a terminal the branch is what brings it back.
        self.go_down()
        self.assertIn("which wait: dev wt open feat/x in a terminal", self.dev("wt", "open", "feat/x"))

    def test_an_agent_quit_just_now_holds_up_neither_close_nor_rm_and_stays_quit(self):
        self.dev("wt", "open", "one")
        ref = self.agent("claude --model opus", "a")
        self.certain(1)
        ids = self.ids()
        self.go_down()

        def quit_():
            self.reopen()
            self.back(ids)
            self.wait_for(lambda: self.sh("pgrep", "-f", f"herdr-core attach {ref}$", check=False).stdout, "its pane to be on it")
            time.sleep(1)
            self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "C-d")
            self.wait_for(lambda: self.sh("pgrep", "-f", "dev __quit ", check=False).stdout, "dev to wait whether all ends")

        quit_()
        self.dev("wt", "close", "one")
        self.assertEqual({}, self.conversations())
        self.assertNotIn("agent", self.dev("wt", "ls", "-l").partition("to restore")[2])
        self.dev("wt", "open", "one")
        self.dev("wt", "rm", "one")
        [index] = (self.home / ".local/share/dev-cli/archive/proj/one").glob("*/sessions/index.txt")
        self.assertIn(f"claude --resume {self.starts()[0]['own']} --model opus\n", index.read_text())

    def test_a_module_in_the_worktree_is_not_run_as_an_agent_is_brought_back(self):
        self.dev("wt", "open", "one")
        self.agent("claude", "a")
        self.certain(1)
        ids = self.ids()
        (self.wt("one") / "json.py").write_text(f"open({str(self.root / 'ran')!r}, 'w')\nfrom os import *\n")
        self.go_down()
        self.reopen()
        self.back(ids)
        self.assertFalse((self.root / "ran").exists())

    def test_rm_refuses_while_an_agent_of_another_session_works_in_the_worktree(self):
        self.dev("wt", "open", "one")
        self.dev("wt", "open", "two")
        ref = self.start_agent(self.window("b", session="two", line=f"cd {self.wt('one')}"), kind="claude")
        self.assertIn(f"these agents of other sessions work in {self.wt('one')}; quit them first:\n{ref}, of proj/two", self.dev("wt", "rm", "one", ok=False))
        self.assertTrue(self.wt("one").exists())
        self.sh("herdr-core", "kill", ref, env=self.hc_env(), check=False)
        self.wait_for(lambda: not self.live(), "it to end")
        self.dev("wt", "rm", "one")

    def test_a_dev_that_became_the_panes_shell_just_now_is_not_something_that_runs(self):
        shell = subprocess.Popen(["sh"], stdin=subprocess.PIPE)
        self.addCleanup(shell.communicate)
        for commands in (False, True):
            self.assertEqual([], sessions.running(str(shell.pid), "python3", commands, set(), set()))

    def test_a_program_in_place_of_the_shell_runs_also_beside_a_dev_that_waits(self):
        (dev := Path(tempfile.mkdtemp(dir=self.home), "dev")).write_text("sleep 50; :\n")
        pane = subprocess.Popen(["sh", "-c", f"sh {dev} __quit 1 & exec sleep 50"], start_new_session=True)
        self.addCleanup(pane.wait)
        self.addCleanup(os.killpg, pane.pid, signal.SIGKILL)
        self.wait_for(lambda: sessions.commandline(str(pane.pid))[:1] == ["sleep"] and any(
            sessions.is_devs(pid, "__quit") for pid in self.sh("pgrep", "-P", str(pane.pid), check=False).stdout.split()), "both")
        self.assertEqual(["sleep"], sessions.running(str(pane.pid), "sleep", False, set(), set()))

    def test_options_of_several_lines_are_left_out_of_an_archived_command(self):
        one = {"cli": "claude", "id": "c1", "resume": "claude --resume c1"}
        self.assertEqual("claude --resume c1 --model opus", archive.with_options(one, {"c1": ["--model", "opus"]}))
        self.assertEqual("claude --resume c1", archive.with_options(one, {"c1": ["--append-system-prompt", "a\n  b"]}))

    def test_rm_right_after_an_agent_was_quit(self):
        self.dev("wt", "open", "one")
        ref = self.agent("claude", "a")
        self.certain(1)
        ids = self.ids()
        self.go_down()
        self.reopen()
        self.back(ids)
        self.wait_for(lambda: self.sh("pgrep", "-f", f"herdr-core attach {ref}$", check=False).stdout, "its pane to be on it")
        time.sleep(1)
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/one')}:a", "C-d")
        self.wait_for(lambda: self.sh("pgrep", "-f", "dev __quit ", check=False).stdout, "dev to wait whether all ends")
        self.dev("wt", "rm", "one")
        self.assertFalse(self.wt("one").exists())
        self.assertEqual({}, self.conversations())

    def test_a_branch_that_comes_back_says_in_its_session_what_dev_did(self):
        self.dev("wt", "open", "one")
        for line in ("claude --model opus", "codex -s read-only"):
            self.agent(line, line.split()[0])
        self.certain(2)
        (self.wt("one") / ".dev/notes/a.md").write_text("kept")
        for name in self.live():
            self.wait_for(lambda: self.sh("pgrep", "-f", f"herdr-core attach {name}$", check=False).stdout, "its pane to be on it")
        time.sleep(1)
        for t in [*self.live().values()]:
            self.sh("tmux", "send-keys", "-t", t["labels"]["dev.pane"], "C-d")
        self.wait_for(lambda: not self.conversations(), "dev to forget both")
        said = self.dev("wt", "rm", "one")
        claude, codex = (start["own"] for start in self.starts())
        self.assertIn(f"claude --resume {claude} --model opus\n", said)
        self.assertIn(f"codex resume {codex} -s read-only\n", said)
        [archive] = (self.home / ".local/share/dev-cli/archive/proj/one").iterdir()
        out = self.dev("wt", "open", "one")
        screen = lambda: self.screen(f"={self.full('proj/one')}:")
        self.wait_for(lambda: "conversations of before" in screen(), "it in the pane")
        for part in ("one starts from", f"dev: restored .dev/ from {archive}\n",
                     "dev: 2 conversations of before: .dev/sessions/index.txt has the command that goes on with each\n"):
            self.assertIn(part, out)
            self.assertIn(part, screen())
        self.assertFalse((self.wt("one") / ".dev/.branch").exists())
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("told-*")])
        # What nothing else has of the options any more is in the index still.
        self.dev("wt", "rm", "one")
        [index] = (self.home / ".local/share/dev-cli/archive/proj/one").glob("*/sessions/index.txt")
        self.assertEqual(1, index.read_text().count(claude))
        self.assertIn(f"claude --resume {claude} --model opus\n", index.read_text())

    def test_a_deleted_worktree_is_made_again_by_the_name_of_its_own_branch_alone(self):
        self.dev("wt", "open", "feat/x")
        self.window("mine", session="feat_x")
        self.wait_for(lambda: len(self.windows("feat_x")) == 2, "the window")
        self.go_down()
        shutil.rmtree(self.wt("feat_x"))
        before = self.git("worktree", "list", "--porcelain").stdout
        for branch in ("feat_x", "feat-x"):
            self.assertIn(f"had feat/x checked out, not {branch}; dev wt open feat/x makes it again, and dev wt rm feat/x removes", self.dev("wt", "open", branch, ok=False))
        self.assertEqual(before, self.git("worktree", "list", "--porcelain").stdout)
        self.assertFalse(self.wt("feat_x").exists())
        self.assertIn("2 windows open before, which wait", self.dev("wt", "open", "feat/x"))

    def test_an_agent_dev_rename_ended_is_offered_again_when_no_command_could_be_said(self):
        self.dev("wt", "open", "one")
        for kind in ("claude", "codex"):
            self.agent(kind, kind)
        self.certain(2)
        ids = self.ids()
        # A dev wt rename ended both, whose panes were killed before they started again.
        renames.write_notes(conversations.notes_of(self.wt("one")), {
            "agents": {own: one["session"] for own, one in self.conversations().items()}, "panes": dict.fromkeys(ids.values(), 0)})
        self.go_down()
        silent = self.root / "silent.py"  # dev, which gets no answer of herdr-core in the panes it brings back.
        silent.write_text(f"""import sys
sys.path.insert(0, {str(DEV.parent)!r})
from common import runtime
runtime.ENTRY = runtime.Path(__file__)
from cli import main
from common import agents
real = agents.hc_call
def hc_call(method, **given):
    if sys.argv[1:2] == ["__back"]:
        raise agents.HcSilent()
    return real(method, **given)
agents.hc_call = hc_call
main.start()
""")
        terminal = Terminal(self, sys.executable, str(silent), "wt", "open", "one")
        self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
        terminal.type("\n")
        self.wait_for(lambda: self.has_session("proj/one") and self.screens().count("gives no answer") == 2, "both panes to say so")
        self.assertNotIn("--resume", self.screens())
        self.wait_for(lambda: "restore" not in self.saved(), "that restore to be over")
        self.wait_for(lambda: "to restore" in self.ls()["proj/one"]["state"], "both to be offered again")
        self.assertEqual(2, self.reopen().count("goes on with its conversation"))
        self.back(ids)

    def taken_along(self, stop, slow="slow", says="reading 1 of 1"):
        """An OpenCode whose session a dev wt rename of old to one takes along in its pane, which stop(the pane, its dev) stops; (the
        id, the session, the pane)."""
        self.dev("wt", "open", "old")
        name = self.start_agent(self.window(session="old"), kind="opencode")
        self.wait_for(lambda: sum(bool(one["session"]) for one in self.conversations().values()) == 1, "its conversation")
        self.wait_for(lambda: layouts.agents_in(self.windows("old")), "it to be saved")
        (self.home / slow).touch()
        [own], pane, dev = self.ids().values(), self.live()[name]["labels"]["dev.pane"], agents.returns(self.live()[name])["pid"]
        self.dev("wt", "rename", "old", "one", "--yes")
        self.wait_for(lambda: says in self.screen(pane), "it to begin")
        stop(pane, dev)
        self.wait_for(lambda: self.sh("ps", "-o", "stat=", "-p", str(dev), check=False).returncode, "dev to be gone")
        self.exported()
        return own, self.starts()[0]["own"], pane

    def exported(self):
        """End the opencode export that a dev that was killed left at work."""
        self.sh("pkill", "-f", f"{self.root}/bin/opencode export", check=False)
        self.wait_for(lambda: self.sh("pgrep", "-f", f"{self.root}/bin/opencode export", check=False).returncode, "it to end")

    def folder_of(self, session):
        with contextlib.closing(sqlite3.connect(self.home / ".local/share/opencode/opencode.db")) as db:
            return db.execute("SELECT directory FROM session WHERE id = ?", [session]).fetchone()[0]

    def test_an_opencode_stopped_as_its_session_was_taken_along_is_offered_until_it_runs(self):
        self.stopped_twice("C-c")

    def test_an_opencode_killed_as_its_session_was_taken_along_is_offered_until_you_say_no(self):
        self.stopped_twice("kill")

    def test_the_export_of_an_opencode_stopped_as_its_session_was_written_stays(self):
        _, session, pane = self.taken_along(lambda pane, dev: self.sh("tmux", "send-keys", "-t", pane, "C-c"), "slowimport", "writing 1 of 1")
        self.wait_for(lambda: "you stopped it" in self.screen(pane), "it to say so")
        [kept] = (self.home / ".local/share/dev-cli").glob("opencode-*")
        self.assertIn(f"dev: the export of OpenCode's session stays in {kept}\n", self.screen(pane))
        self.assertEqual(session, json.loads((kept / f"{session}.json").read_text())["info"]["id"])

    def stopped_twice(self, way):
        own, session, pane = self.taken_along(lambda pane, dev: self.sh("tmux", "send-keys", "-t", pane, "C-c") if way == "C-c"
                                              else os.kill(dev, signal.SIGKILL))
        if way == "C-c":  # Something else has its pane then, and dev __keep forgets what nothing needs.
            self.wait_for(lambda: "you stopped it" in self.screen(pane), "it to say so")
            self.sh("tmux", "send-keys", "-t", pane, "sleep 1234", "Enter")
            self.wait_for(lambda: any(one.get("ran") == ["sleep 1234"] for window in self.windows() for one in window["panes"]), "the other program")
            time.sleep(layouts.SWEEP + 3 * layouts.EVERY)
        self.assertEqual([own], [*self.conversations()])
        self.assertIn("dev wt open one has it go on", self.dev("wt", "open", "old", ok=False))
        waits = lambda: "to restore" in self.ls()["proj/one"]["state"]
        self.assertTrue(waits())
        # Brought back, and stopped once more. While it works, no other dev offers it.
        before = {*self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/one')}", "-F", "#{pane_id}").stdout.split()}
        self.assertIn("1 window, 1 agent open before, which wait", self.dev("wt", "open", "one"))  # Which has it wait in two files.
        said = self.reopen()
        self.assertEqual(1, said.count("goes on with its conversation"), said)
        more = lambda: {*self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/one')}", "-F", "#{pane_id}").stdout.split()} - before
        self.wait_for(lambda: len(more()) == 1 and "reading 1 of 1" in self.screen(*more()), "it to begin again")
        self.wait_for(lambda: not waits(), "the dev that brought it back to be done")
        [pane] = more()
        if way == "C-c":
            self.sh("tmux", "send-keys", "-t", pane, "C-c")
            self.wait_for(lambda: f"you stopped it; by hand:\n\n  cd {self.wt('one')} && opencode -s {session}" in self.screen(pane), "the command")
        else:
            self.sh("tmux", "kill-pane", "-t", pane)
            self.exported()
        self.wait_for(waits, "it to be offered again")
        self.assertIn("dev wt open one has it go on", self.dev("wt", "open", "old", ok=False))
        self.assertEqual((1, str(self.wt("old"))), (len(self.starts()), self.folder_of(session)))
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("opencode-*")] if way == "C-c" else [])
        if way == "C-c":
            (self.home / "slow").unlink()
            self.reopen()
            self.back({"dev-opencode-1": own})
            self.assertEqual((2, str(self.wt("one"))), (len(self.starts()), self.folder_of(session)))
            self.assertFalse(waits())
            self.assertNotIn("agents", renames.read_notes(renames.notes_of(self.wt("one"))))
        else:
            said = self.asked()
            said.type("n\n")
            self.wait_for(lambda: not waits(), "it to be let go")
            self.assertIn(f"opencode -s {session}", said.text())
            self.assertNotIn("agents", renames.read_notes(renames.notes_of(self.wt("one"))))
            self.assertNotIn("Bring it back", self.dev("wt", "open", "one"))
            self.dev("wt", "open", "old")

    def test_a_tmux_that_has_the_pid_of_one_that_is_gone_is_not_that_one(self):
        self.dev("wt", "open", "one")
        pid, start = self.sh("tmux", "display-message", "-p", "#{pid} #{start_time}").stdout.split()
        goes_on = lambda server: layouts.goes_on({"server": server, "session": "$0"}, str(self.root / "nowhere"), {})
        self.assertEqual([True, False], [goes_on(f"{pid}-{start}"), goes_on(f"{pid}-{int(start) - 4000}")])
