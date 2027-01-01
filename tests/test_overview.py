"""dev -a, the list of worktrees and agents, on a terminal of its own, and dev __blocked."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from support import DEV, DevCase, but, fresh

sys.path.insert(0, str(DEV.parent))
from cli import overview  # noqa: E402


class Choice(unittest.TestCase):
    """The list without a terminal, where what is there changes at a known moment."""

    def setUp(self):
        self.curses = mock.MagicMock(error=type("error", (Exception,), {}), KEY_ENTER=343, KEY_UP=259, KEY_DOWN=258)
        self.window = mock.MagicMock()
        self.window.getmaxyx.return_value = 40, 120
        self.feed = types.SimpleNamespace(worktrees=None, unsure="", screen=(None, []), fresh=threading.Event(), show=lambda wanted: None,
                                          tree=types.SimpleNamespace(failed={}))
        self.list = overview.List(self.curses, self.window, self.feed, "", "")

    def there(self, *names, agents=()):
        """Have the feed bring open worktrees with these names, each with agents."""
        self.feed.worktrees = [{"repo": "proj", "name": f"proj/{name}", "label": name, "main": False, "folder": "/", "listed": True,
                                "failed": False, "open": True, "gone": False, "waits": "", "cut": False, "rank": 1, "agents": [
                                    {"ref": ref, "at": "", "pane": "", "kind": "claude", "name": ref, "short": ref, "title": "", "state": "idle"}
                                    for ref in agents]} for name in names]
        self.feed.fresh.set()

    def choose(self, *steps):
        """The label chosen, None for none, with each step (what happens until, the next key or None)."""
        left = iter(steps)

        def key():
            happens, pressed = next(left, (None, "\x1b"))
            if happens:
                happens()
            if pressed is None:
                raise self.list.curses.error
            return pressed

        self.window.get_wch.side_effect = key
        self.feed.worktrees = None
        chosen = overview.List(self.curses, self.window, self.feed, "", "").choose()
        return chosen and chosen[0]["label"]

    def test_enter_as_the_choice_goes_takes_nothing_that_was_not_shown_chosen(self):
        three, two = lambda: self.there("one", "two", "three"), lambda: self.there("two", "three")
        self.assertEqual("one", self.choose((three, None), (None, "\r")))
        self.assertIsNone(self.choose((three, None), (two, "\r")))
        self.assertEqual("two", self.choose((three, None), (two, "\r"), (None, "\r")))
        self.assertEqual("three", self.choose((three, None), (two, None), (None, 258), (None, "\r")))
        self.assertIsNone(self.choose((lambda: self.there("one"), "n"), (None, "x"), (lambda: self.there("one", "nx"), "\r")))
        # What was typed before there was a list counts once it is there.
        self.assertEqual("three", self.choose((None, "h"), (None, "\r"), (three, None)))

    def test_a_choice_that_has_no_longer_what_was_typed_takes_two_enters(self):
        def there(state):
            self.there("one", agents=["dev-claude-1"])
            self.feed.worktrees[0]["agents"][0]["state"] = state
        blocked, working = (lambda: there("blocked")), (lambda: there("working"))
        typed = [(blocked, "b"), *((None, key) for key in "locked")]
        self.assertEqual("one", self.choose(*typed, (None, "\r")))
        self.assertIsNone(self.choose(*typed, (working, "\r")))
        self.assertIsNone(self.choose(*typed, (working, None), (None, "\r")))
        self.assertIn("has no longer what you typed, it is working. Enter goes there", str(self.window.addstr.call_args_list))
        self.assertEqual("one", self.choose(*typed, (working, None), (None, "\r"), (None, "\r")))
        self.assertEqual("one", self.choose(*typed, (working, None), (blocked, "\r")))

    def test_the_last_agent_may_go_while_the_list_is_drawn(self):
        self.there("one", agents=["dev-claude-1"])
        self.list.arrange()
        self.there("one")
        self.list.draw()
        self.assertTrue(any("claude" in str(call) for call in self.window.addstr.call_args_list))


class Overview(DevCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.terminal, "kill-server", check=False)

    # The terminal is a tmux of its own, apart from the one dev works with: it draws what a program writes and tells it.

    def terminal(self, *args, check=True):
        return self.sh(shutil.which("tmux"), "-S", str(self.root / "terminal.sock"), "-f", "/dev/null", *args, check=check).stdout

    def test_the_pane_it_runs_in_is_no_preview_of_itself(self):
        self.dev("wt", "open", "feat")
        pane = self.pane_of("proj/feat")
        self.sh("tmux", "resize-window", "-t", pane, "-x", "160", "-y", "40")
        self.sh("tmux", "send-keys", "-t", pane, f"{sys.executable} {DEV} -a", "Enter")
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-t", pane).stdout
        self.wait_for(lambda: "dev -a runs in this pane" in screen(), "the line")
        time.sleep(3)
        self.assertEqual(1, screen().count("dev -a runs in this pane"))

    def start(self, *command, size=(160, 40), cwd=None):
        """Run command, by default dev -a, in the terminal."""
        # One that is on its way out still takes the new one's connection, and drops it.
        if pid := self.terminal("display-message", "-p", "#{pid}", check=False).strip():
            self.terminal("kill-server", check=False)
            self.wait_for(lambda: self.sh("ps", "-o", "stat=", "-p", pid, check=False).stdout.strip()[:1] in ("", "Z"), "the terminal to end")
        command = shlex.join(command or (sys.executable, str(DEV), "-a"))
        self.terminal("new-session", "-d", "-x", str(size[0]), "-y", str(size[1]), "-c", str(cwd or self.root),
                      f"unset TMUX TMUX_PANE; {command}; echo \"ended $?\"; exec sleep 1000", ";", "set", "status", "off")

    def screen(self):
        return self.terminal("capture-pane", "-p")

    def see(self, *texts):
        try:
            self.wait_for(lambda: all(text in self.screen() for text in texts), str(texts))
        except AssertionError as error:
            self.fail(f"{error}; there is:\n{self.screen()}")

    def press(self, *keys):
        self.terminal("send-keys", *keys)

    def chosen(self):
        """The line that is reversed."""
        line = next((line for line in self.terminal("capture-pane", "-p", "-e").splitlines() if "\x1b[7m" in line), "")
        return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", line).split("│")[0].split())

    def agent(self, name, *lines, kind="claude"):
        """An agent in the open session name, given lines; its name in herdr-core."""
        ref = self.start_agent(self.pane_of(name), kind=kind)
        self.say(ref, *lines)
        return ref

    def say(self, ref, *lines):
        for line in lines:
            self.sh("herdr-core", "send", "--force", ref, line, env=self.hc_env())
            self.wait_for(lambda: self.sh("herdr-core", "read", ref, env=self.hc_env()).stdout.count(f"got: {line}"), line)

    def order(self, *texts):
        """Assert that the lines with texts are on the screen in this order."""
        lines = self.screen().splitlines()
        at = [next((n for n, line in enumerate(lines) if text in line.split("│")[0]), -1) for text in texts]
        self.assertNotIn(-1, at, "\n".join(lines))
        self.assertEqual(sorted(at), at, "\n".join(lines))

    def client_window(self):
        """What the client of dev's tmux shows: session, without its key, and window."""
        return self.sh("tmux", "list-clients", "-F", "#{client_session}:#{window_index}", check=False).stdout.strip()[3:]

    def test_the_blocked_come_first_the_closed_last_and_what_is_chosen_stays_so(self):
        self.agent_setup()
        self.sh("git", "clone", "-q", "origin.git", "another")
        for name in ("calm", "old", "wait"):
            self.dev("wt", "open", name)
        self.dev("wt", "close", "old")
        self.dev("wt", "open", "x", cwd=self.root / "another")
        calm = self.agent("proj/calm", "title Tidy the kitchen drawer")
        wait = self.agent("proj/wait", "title Move the gauge", "block here")
        self.start()
        self.see("1 blocked", "blocked", "got: block here")  # With the end of the agent's screen beside it.
        self.order("proj", "wait", "claude move-the-gauge", "calm", "claude tidy-the-kitchen-drawer", "another", "x", "another, closed",
                   "main", "proj, closed", "old")
        self.assertEqual("claude move-the-gauge blocked", self.chosen())
        self.see("proj-claude-move-the-gauge: Move the gauge")
        self.started_by(wait, calm)
        self.see("Move the gauge, started by proj-claude-tidy-the-kitchen-drawer")
        # Another is chosen, and the first gets something else to do: the rows change places, the choice does not go.
        self.press("Down", "Down")
        self.wait_for(lambda: self.chosen() == "claude tidy-the-kitchen-drawer idle", "the other agent")
        self.see("got: title Tidy")
        self.say(calm, "block too")
        self.say(wait, "rest")
        self.wait_for(lambda: self.chosen() == "claude tidy-the-kitchen-drawer blocked", "the new state")
        self.order("calm", "wait")
        # One that ends gives its place to its worktree.
        self.sh("herdr-core", "kill", calm, env=self.hc_env(), check=False)  # Which says that it went.
        self.wait_for(lambda: self.chosen() == "calm", "the worktree")
        self.press("Escape")
        self.see("ended 0")

    def test_typing_searches_every_word_and_enter_goes_there(self):
        self.agent_setup()
        self.dev("wt", "open", "feat/login")
        self.dev("wt", "open", "other")
        self.dev("wt", "open", "old")
        self.dev("wt", "close", "old")
        self.agent("proj/feat_login", "title Mend the lamp")
        self.sh("tmux", "new-window", "-d", "-t", f"={self.full('proj/feat_login')}:")
        self.start()
        self.see("mend-the-lamp")
        self.press("lamp PROJ")
        self.wait_for(lambda: self.chosen() == "claude mend-the-lamp idle", "the agent")
        self.assertNotIn("other", self.screen())
        self.assertIn("feat/login", self.screen())
        self.press("zz")
        self.see("nothing has these words")
        self.press("Enter")  # Which goes nowhere.
        self.press("C-u")
        self.see("other")
        # A closed worktree is opened as dev wt open <branch> does it, its .dev/ made again.
        shutil.rmtree(self.wt("old") / ".dev")
        self.press("closed old", "Enter")
        self.wait_for(lambda: self.client_window() == "proj/old:0", "the worktree")
        self.assertTrue((self.wt("old") / ".dev").is_dir())

    def test_enter_goes_to_the_agents_own_window_from_a_popup_and_from_a_terminal(self):
        if tuple(map(int, re.search(r"(\d+)\.(\d+)", self.sh("tmux", "-V").stdout).groups())) < (3, 3):
            self.skipTest("display-popup has -B and -e since tmux 3.3")
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.agent("proj/feat")
        full = self.full("proj/feat")
        self.sh("tmux", "new-window", "-t", f"={full}:")
        self.start()
        self.see("feat-1")
        self.press("feat-1", "Enter")
        self.wait_for(lambda: self.client_window() == "proj/feat:0", "the agent's window")
        # From a popup over another session, whose own window is not the agent's.
        self.sh("tmux", "select-window", "-t", f"={full}:1")
        self.start("tmux", "attach-session", "-t", f"={self.full('proj')}")
        self.wait_for(lambda: self.client_window() == "proj:0", "the session")
        popup = [shutil.which("tmux"), "-S", str(self.root / "tmux.sock"), "display-popup", "-EE", "-B", "-w", "100%", "-h", "100%",
                 "-e", f"PATH={self.env['PATH']}", f"{sys.executable} {DEV} -a"]
        shown = subprocess.Popen(popup, env=self.env)
        self.addCleanup(shown.wait)
        self.addCleanup(shown.kill)  # A popup that is open still, as after a failure, would be waited for.
        self.see("● main", "feat-1")
        self.wait_for(lambda: self.chosen() == "● main", "it to be chosen, and not " + self.chosen())
        self.press("feat-1", "Enter")
        self.wait_for(lambda: self.client_window() == "proj/feat:0", "the agent's window")

    def test_agents_without_a_window_a_session_or_a_worktree_are_reached_too(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "gone")
        for name in ("feat", "gone"):
            self.agent(f"proj/{name}", f"title Ask about {name}")
            self.sh("tmux", "kill-session", "-t", f"={self.full(f'proj/{name}')}")
        self.git("worktree", "remove", "-f", "-f", str(self.wt("gone")))
        self.start(cwd=self.main)
        self.see("ask-about-feat", "ask-about-gone", "no session", "no worktree")
        self.press("feat ask")
        self.see("Enter opens a session with a window for it. dev wt close -f feat ends it.")
        self.press("Enter")
        self.wait_for(lambda: self.client_window() == "proj/feat:1", "a window of its own")
        self.see("got: title Ask about feat")
        self.assertIn("claude: idle", self.ls()["proj/feat"]["state"])
        # Now it is in a window, which is gone to rather than another made.
        self.start()
        self.press("ask-about-feat", "Enter")
        self.wait_for(lambda: self.client_window() == "proj/feat:1", "the same window")
        self.start()
        self.press("ask-about-gone")
        self.see("Enter shows it in this terminal", "Outside a repository, dev wt close -f proj/gone ends it")
        self.press("Enter")
        self.see("got: title Ask about gone")
        self.assertFalse(self.has_session("proj/gone"))

    def test_a_slow_link_gets_only_what_changed(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        agent = self.agent("proj/feat")
        self.start(size=(80, 24))
        self.see("idle")
        self.press("Down", "Down")
        self.wait_for(lambda: self.chosen() == "claude feat-1 idle", "the agent")
        sent = self.root / "sent"
        self.terminal("pipe-pane", f"cat > {sent}")
        self.wait_for(sent.exists, "the pipe")
        time.sleep(5)  # Two looks and more, which find nothing new.
        self.assertEqual("", sent.read_text())
        self.say(agent, "work")
        self.see("working")
        self.assertLess(len(sent.read_text()), 100)

    def test_it_fits_a_phone_and_keeps_the_choice_in_view(self):
        for number in range(30):
            self.git("worktree", "add", "-q", "--lock", "--reason", "use dev rm, which archives .dev", "-b", f"w{number:02}",
                     str(self.wt(f"w{number:02}")))
        self.dev("wt", "open", "feature/with_a_name_that_is_far_too_long_for_a_telephone")
        self.start(size=(45, 20))
        self.see("…", "w05")
        self.press(*["Down"] * 25)
        self.wait_for(lambda: self.chosen() == "w23", "the choice in view")
        self.press("NPage", "NPage", "NPage")
        self.wait_for(lambda: self.chosen() == "w29", "the last")
        self.press("PPage", "PPage", "PPage", "PPage")
        self.wait_for(lambda: self.chosen().startswith("feature/with"), "the first")
        self.order("proj", "feature/with")  # Its heading is in view again.
        self.terminal("resize-window", "-x", "120", "-y", "40")
        self.see("telephone", "w29")

    def test_a_silent_herdr_core_delays_neither_the_list_nor_the_status_line(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        blocked = lambda: self.dev("__blocked")
        self.assertEqual("", blocked())  # Without herdr-core, which it does not start.
        self.assertEqual([], self.hc_live())
        agent = self.agent("proj/feat")
        self.assertEqual("", blocked())
        self.say(agent, "block")
        self.assertEqual("1 blocked\n", blocked())
        self.start()
        self.see("1 blocked")
        self.silence_hc()
        self.assertEqual("", blocked())
        self.see("gives no answer", "feat-1")
        self.press("other", "Enter")
        self.wait_for(lambda: self.client_window() == "proj/other:0", "the worktree")

    def test_what_the_status_line_runs_imports_next_to_nothing(self):
        said = self.sh(sys.executable, "-X", "importtime", str(DEV), "__blocked").stderr
        ours = {name for name in re.findall(r"\| +([\w.]+)$", said, re.M) if name.partition(".")[0] in ("cli", "common", "web")}
        self.assertEqual({"common", "common.blocked"}, ours | {"common"})
        for name in ("argparse", "subprocess", "pathlib", "sqlite3"):
            self.assertNotRegex(said, rf"\| +{name}\n")

    def test_a_repository_that_cannot_be_listed_is_not_shown_as_one_without_worktrees(self):
        self.sh("git", "clone", "-q", "origin.git", "another")
        self.dev("wt", "open", "x", cwd=self.root / "another")
        self.dev("wt", "close", "x", cwd=self.root / "another")
        self.dev("wt", "open", "feat")
        half = self.half_made(self.root / "another")
        self.start()
        self.see("feat", "worktrees not listed", "The worktrees of another could not be listed: ", "commondir")
        self.order("another", "worktrees not listed", "proj")
        shutil.rmtree(half)
        self.start()
        self.see("another, closed", "  x")
        self.assertNotIn("not listed", self.screen())

    def test_a_repository_that_failed_shares_no_row_with_an_agent_or_another_repository(self):
        rows = lambda: overview.rows_of(overview.worktrees_of(tree))
        agent = {"ref": "dev-claude-1", "at": "", "pane": "", "kind": "claude", "name": "x", "short": "x", "title": "", "state": "idle", "folder": "/"}
        tree = types.SimpleNamespace(shown={}, repos={}, failed={"another": "no"}, live=set(), agents={"another": [agent]})
        keys = [row["key"] for row in rows() if row["key"]]
        self.assertEqual(sorted({*keys}), sorted(keys))
        self.assertEqual(1, sum(bool(row["agent"]) for row in rows()))
        self.assertEqual(1, sum(bool(row.get("heading")) for row in rows()))
        # my-app is open; my.app, whose sessions would have the same names, is the one that failed.
        tree = types.SimpleNamespace(shown={"my-app": [("my-app", "main", "/", True)]}, repos={"my-app": [("my-app", "main", "/", True)], "my.app": []},
                                     failed={"my.app": "no"}, live={"my-app"}, agents={"my-app": [agent]})
        self.assertEqual({"my-app": (True, 1), "my.app": (False, 0)},
                         {one["repo"]: (one["open"], len(one["agents"])) for one in overview.worktrees_of(tree)})
        self.assertEqual(["my-app"], [row["worktree"]["repo"] for row in rows() if row["agent"]])

    def test_a_worktree_removed_meanwhile_is_not_made_again(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "close", "feat")
        one = {"repo": "proj", "name": "proj/feat", "label": "feat", "main": False, "folder": str(self.wt("feat")), "listed": True}
        opened = lambda **other: self.sh(sys.executable, "-c", f"from cli.overview import session_of; print(session_of({({**one, **other})!r}))",
                                         env={"PYTHONPATH": str(DEV.parent)}, check=False)
        self.assertIn("proj/feat", opened().stdout)
        self.dev("wt", "rm", "feat")
        for other in ({}, {"label": "detached 1234"}):
            self.assertIn("proj/feat is there no more", opened(**other).stderr)
        self.assertFalse(self.wt("feat").exists() or self.has_session("proj/feat"))

    def test_looking_repairs_no_worktree(self):
        self.dev("wt", "open", "feat")
        moved = self.root / "moved"
        self.main.rename(moved)
        link = (self.wt("feat") / ".git").read_text()
        self.start(cwd=moved)
        self.see(">", "proj")
        self.press("Escape")
        self.see("ended 0")
        self.assertEqual(link, (self.wt("feat") / ".git").read_text())

    def test_it_opens_anywhere_and_names_no_repository(self):
        self.dev("wt", "open", "feat")
        self.sh("git", "clone", "-q", "origin.git", "fresh")
        self.sh("git", "clone", "-q", "origin.git", "no name")
        self.sh("git", "init", "-q", str(self.wt("feat") / ".dev"))
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.root / "origin.git"), "sub")
        lost = self.root / "lost"
        lost.mkdir()
        (lost / ".git").write_text(f"gitdir: {self.root}/nowhere/.git/worktrees/lost\n")
        for folder in ("fresh", "no name", "origin.git", "lost", self.main / "sub", self.wt("feat") / ".dev"):
            with self.subTest(folder):
                self.start(cwd=self.root / folder)
                self.see(">", "feat", "proj", "proj/feat")
                self.press("Escape")
                self.see("ended 0")
        self.assertEqual("", self.sh("git", "-C", "fresh", "config", "--get", "dev.name", check=False).stdout)

    def test_without_a_terminal_or_with_a_branch_it_says_so(self):
        self.assertIn("needs a terminal", self.dev("-a", ok=False))
        self.assertIn("takes nothing more", self.sh(sys.executable, str(DEV), "-a", "feat", cwd=self.main, check=False).stderr)


class StateTests(unittest.TestCase):
    def test_only_one_that_has_long_begun_nothing_is_said_to_wait(self):
        now = time.time() * 1000
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "dev-cli/conversations"
            folder.mkdir(parents=True)
            for own, why in (("a", "starting"), ("b", ""), ("c", "title")):
                (folder / f"{own}.json").write_text(json.dumps({"id": own, "why": why}))
            (folder / "d.json").write_text("{")
            blocked = fresh("common.blocked", os=but(os, environ={"XDG_DATA_HOME": root}))
            agent = lambda own, age, state=None: {"labels": {"dev.id": own}, "created_ms": now - age * 1000, "status": state and {"state": state}}
            for terminal, word in ((agent("a", 90), "not begun"), (agent("a", 20), "unknown"), (agent("a", 90, "idle"), "idle"), (agent("a", 90, "blocked"), "blocked"),
                                   (agent("b", 90), "unknown"), (agent("c", 90), "unknown"), (agent("d", 90), "unknown"), (agent("e", 90), "unknown"), ({}, "unknown")):
                self.assertEqual(word, blocked.state_of(terminal))
        self.assertEqual(("2 blocked, 1 not begun", "1 not begun", ""), tuple(map(blocked.who_wait, (["blocked", "not begun", "idle", "blocked"], ["not begun"], ["idle"]))))


if __name__ == "__main__":
    unittest.main()
