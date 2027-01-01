"""The names agents have and are shown by."""

import contextlib
import fcntl
import json
import os
import re
import sqlite3
import sys
import unittest
from pathlib import Path

from support import DEV, DevCase, but, fresh

sys.path.insert(0, str(DEV.parent))
from common.agents import headless  # noqa: E402
from common.names import Titles, codex_on_screen, kind_in, lock_device, serves, short_name, shown_names, title_slug  # noqa: E402

CODEX_ID, AGY_ID = "01a2adb5-f9ca-76f3-aa2f-b7d8be237895", "8c0f1d6e-0000-4000-8000-000000000001"


class NameTests(DevCase):
    def setUp(self):
        super().setUp()
        self.agent_setup()

    def start(self, branch, kind="claude"):
        self.dev("wt", "open", branch)
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(f'proj/{branch}')}:",
                       "-c", str(self.wt(branch))).stdout.strip()
        return self.start_agent(pane, kind=kind)

    def say(self, name, text):
        self.sh("herdr-core", "send", name, text, env=self.hc_env())

    def listed(self):
        """The names dev wt ls -l shows."""
        return sorted(re.findall(r"(?m)^  (?:no pane|\d+\.\d+)  (\S+)  (?:idle|working|blocked|unknown)(?:, .*)?$", self.dev("wt", "ls", "-l")))

    def shows(self, *names):
        self.wait_for(lambda: self.listed() == sorted(names), f"dev wt ls -l to show {names}, not {self.listed()}")

    def records(self):
        """{an agent's id: the names it had}"""
        found = {}
        for line in (self.home / ".local/share/dev-cli/agents.jsonl").read_text(errors="replace").splitlines():
            with contextlib.suppress(ValueError, TypeError):
                entry = json.loads(line)
                name = entry.get("name") if isinstance(entry, dict) else None
                found.setdefault(entry["id"], []).append(name) if name else None
        return found

    def test_an_agent_has_a_number_of_its_own_and_until_it_has_a_title_the_first_free_one_of_its_worktree(self):
        first = self.start("one")
        self.assertEqual(["dev-claude-1", "dev-codex-2", "dev-codex-3", "dev-codex-4"],
                         [first, self.start("one", "codex"), self.start("one", "codex"), self.start("two", "codex")])
        self.shows("proj-claude-one-1", "proj-codex-one-1", "proj-codex-one-2", "proj-codex-two-1")
        self.sh("herdr-core", "kill", "dev-codex-2", env=self.hc_env(), check=False)
        self.wait_for(lambda: len(self.hc_live()) == 3, "it to end")
        self.assertEqual("dev-codex-5", self.start("one", "codex"))
        self.shows("proj-claude-one-1", "proj-codex-one-1", "proj-codex-one-2", "proj-codex-two-1")
        # Each id is another's, also of two that had the same name.
        self.assertEqual(5, len(self.records()))

    def test_an_agent_in_the_main_checkout(self):
        self.dev("wt", "open", "main")
        (self.main / ".dev").mkdir(exist_ok=True)
        self.start_agent(self.pane_of("proj"))
        self.shows("proj-claude-main-1")

    def test_a_number_is_not_given_again_and_an_id_not_even_when_the_record_is_lost(self):
        def restart():
            self.dev("wt", "close", "-f", "one")
            self.sh("herdr-core", "server", "stop", env=self.hc_env())

        self.start("one")
        [first] = self.records()
        restart()
        self.assertEqual("dev-codex-2", self.start("one", "codex"))
        restart()
        record = self.home / ".local/share/dev-cli/agents.jsonl"
        record.write_bytes(b"\xff\xfe\x00 no record\n[1]\n{\"id\": 5, \"ref\": null}\n{\"id\": \"cut o")
        self.assertEqual("dev-claude-1", self.start("one"))
        self.assertEqual([True], [again != first for again in self.records()])
        record.unlink()
        self.assertEqual("dev-claude-2", self.start("one"))  # The one that runs still counts.

    def test_an_agent_starts_and_is_listed_when_the_record_cannot_be_written(self):
        record = self.home / ".local/share/dev-cli/agents.jsonl"
        record.mkdir(parents=True)
        self.assertEqual("dev-claude-1", self.start("one"))
        self.say("dev-claude-1", "title Fix the login")
        self.shows("proj-claude-fix-the-login")

    def test_an_agent_is_shown_by_its_title_and_every_name_it_had_is_kept(self):
        first, second = self.start("one"), self.start("two")
        self.say(first, "title Fix the login")
        self.shows("proj-claude-fix-the-login", "proj-claude-two-1")
        # Two alike get their numbers, wherever they run.
        self.say(second, "title Fix: the login!")
        self.shows("proj-claude-fix-the-login-1", "proj-claude-fix-the-login-2")
        self.say(second, "title \u6f22\u5b57 \u3092\u76f4\u3059")
        self.shows("proj-claude-fix-the-login", "proj-claude-\u6f22\u5b57-\u3092\u76f4\u3059")
        self.say(second, "title Claude Code")  # No title again, as in a new session.
        self.shows("proj-claude-fix-the-login", "proj-claude-two-1")
        ids = {t["name"]: t["labels"]["dev.id"] for t in self.hc_live()}
        self.dev("wt", "close", "-f", "one")
        self.assertEqual(["proj-claude-one-1", "proj-claude-fix-the-login", "proj-claude-fix-the-login-1", "proj-claude-fix-the-login"],
                         self.records()[ids[first]])
        self.assertEqual(["proj-claude-two-1", "proj-claude-fix-the-login-2", "proj-claude-\u6f22\u5b57-\u3092\u76f4\u3059",
                          "proj-claude-two-1"], self.records()[ids[second]])

    def test_a_name_claude_was_given_goes_before_its_terminals_title(self):
        self.start("one")
        [terminal] = self.hc_live()
        name = lambda text, source: self.write(f".claude/sessions/{terminal['pid']}.json", {
            "pid": terminal["pid"], "sessionId": "11111111-aaaa", "name": text, "nameSource": source})
        name("one-4f", "derived")
        self.shows("proj-claude-one-1")
        self.say("dev-claude-1", "title Made by the terminal")
        self.shows("proj-claude-made-by-the-terminal")
        name("My own name", "user")
        self.shows("proj-claude-my-own-name")
        # One Claude Code made stays in the record after /clear, so it counts by the transcript of the session.
        name("Of the last session", "auto")
        self.say("dev-claude-1", "title Claude Code")
        self.shows("proj-claude-one-1")
        # Whatever Claude Code calls the folder: it cuts a long name and ends it with a hash.
        self.write(".claude/projects/-a-long-name-1x2y3z/11111111-aaaa.jsonl", {"type": "ai-title", "aiTitle": "Of this session"})
        self.shows("proj-claude-of-this-session")

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_the_name_codex_records_goes_before_its_terminals_title_when_its_session_is_certain(self):
        self.start("one", "codex")
        self.write(".codex/session_index.jsonl", {"id": CODEX_ID, "thread_name": "Made by Codex"}, {"id": CODEX_ID, "thread_name": "My own"})
        self.say("dev-codex-1", "title Made by Codex | proj")
        self.shows("proj-codex-made-by-codex")
        for n, session in enumerate((CODEX_ID, CODEX_ID[:-1] + "0")):
            lock = self.home / f".codex/thread-writer-locks/{session}.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text("")
            self.say("dev-codex-1", f"open {lock}")
            self.shows("proj-codex-made-by-codex" if n else "proj-codex-my-own")  # With two, which is on the screen?

    def agy_conversation(self, cid, title, parent=""):
        agy = self.home / ".gemini/antigravity-cli"
        (agy / "conversations").mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(agy / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id text PRIMARY KEY, title text, "
                       "parent_conversation_id text)")
            db.execute("REPLACE INTO conversation_summaries VALUES (?, ?, ?)", (cid, title, parent))
        (agy / f"conversations/{cid}.db").write_text("")
        return agy / f"conversations/{cid}.db"

    def test_antigravitys_name_is_of_the_conversation_its_process_holds(self):
        self.agy_conversation(AGY_ID, "Explain the ground plane")
        self.agy_conversation("sub", "A subagent's", AGY_ID)
        self.start("one", "agy")
        self.agy_conversation("other", "Of one that ended here")
        self.shows("proj-agy-one-1")
        if os.path.isdir("/proc/self/fd"):
            held = self.home / f".gemini/antigravity-cli/presence/{AGY_ID}.lock"
            held.parent.mkdir()
            held.touch()
            for file in (held, *(held.parents[1] / f"conversations/{cid}.db" for cid in (AGY_ID, "sub", "other"))):  # As after /clear.
                self.say("dev-agy-1", f"open {file}")
            self.shows("proj-agy-explain-the-ground-plane")
            self.agy_conversation(AGY_ID, "Given with rename")
            self.shows("proj-agy-given-with-rename")
        self.assertNotIn("proj-agy-of-one-that-ended-here", sum(self.records().values(), []))

    def test_codexs_name_is_only_one_it_gave_a_session_whatever_its_terminal_title_has(self):
        self.start("one", "codex")
        long = "A name that goes on and on, until nobody reads it to its end"
        self.write(".codex/session_index.jsonl", {"id": CODEX_ID, "thread_name": "Fix the login"}, {"id": "b", "thread_name": "Fix"},
                   {"id": "c", "thread_name": long}, {"id": "d", "thread_name": "one"})
        for title, name in (("gpt-6 | 84% left", "one-1"), ("one", "one-1"), ("gpt-6 | 83% left", "one-1"), ("\u280b Fix the login | proj", "fix-the-login"),
                            ("gpt-6 | Fix | 83%", "fix"), ("Fixes | one", "one-1"), (long[:40] + "... | one", "a-name-that-goes-on"), ("one | one", "one")):
            self.say("dev-codex-1", f"title {title}")
            self.wait_for(lambda: self.hc_live()[0]["title"] == title, "the title")
            self.assertEqual([f"proj-codex-{name}"], self.listed(), title)

    def test_an_agent_starts_beside_terminals_without_a_name(self):
        self.start("one")
        self.say("dev-claude-1", "run herdr-core run --bg --no-parent sleep 300")
        self.sh("herdr-core", "run", "--bg", "--no-parent", "--label", "dev.session=proj/one", "sleep", "300", env=self.hc_env())
        self.wait_for(lambda: len(self.hc_live()) == 3, "three terminals")
        self.dev("wt", "open", "two")
        pane = self.pane_of("proj/two")
        self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __agent claude", "Enter")
        self.wait_for(lambda: "proj-claude-two-1" in self.listed(), "the agent")
        self.assertEqual(3, len(self.listed()))
        self.assertIn("agent: unknown", self.dev("wt", "ls"))  # Of no kind.
        self.dev("wt", "close", "-f", "one")
        self.wait_for(lambda: self.listed() == ["proj-claude-two-1"], "only the other to run")

    def test_an_agent_starts_whatever_is_wrong_with_the_lock_and_the_record(self):
        data = self.home / ".local/share/dev-cli"
        self.start("one")
        (data / "locks/agents").unlink()
        (data / "locks/agents").mkdir()
        self.assertEqual("dev-claude-2", self.start("one"))
        with (data / "agents.jsonl").open("a") as file:
            file.write(json.dumps({"id": "x", "name": "y", "ref": "dev-codex-" + "9" * 5000}) + "\n")
        self.assertEqual("dev-claude-3", self.start("one"))
        with (data / "agents.jsonl").open("a") as file:  # The highest number there is, so the next is not counted.
            file.write(json.dumps({"id": "x", "name": "y", "ref": "dev-codex-" + "9" * 9}) + "\n")
        self.assertEqual("dev-claude-1000000000", self.start("one"))
        self.assertRegex(self.start("one"), "^dev-claude-[0-9a-f]{16}$")
        self.shows(*(f"proj-claude-one-{n}" for n in range(1, 6)))

    def test_dev_close_and_dev_rm_refuse_with_the_names_shown(self):
        self.start("one")
        self.say("dev-claude-1", "title Fix the login")
        self.shows("proj-claude-fix-the-login")
        self.assertEqual("0o600", oct((self.home / ".local/share/dev-cli/agents.jsonl").stat().st_mode & 0o777))
        for command in ("close", "rm"):
            self.assertIn("\n1.0  proj-claude-fix-the-login  idle", self.dev("wt", command, "one", ok=False))

    def test_an_agent_herdr_core_has_under_another_name_is_listed_and_closed(self):
        self.start("one", "codex")
        self.dev("wt", "open", "two")
        self.sh("herdr-core", "run", "--bg", "--no-parent", "--rm", "--name", "d9-codex", "--cwd", str(self.wt("two")), "--label",
                "dev.session=proj/two", "--label", "dev.kind=codex", "codex", env=self.hc_env())
        self.shows("d9-codex", "proj-codex-one-1")
        self.assertIn("d9-codex", self.dev("wt", "close", "two", ok=False))
        self.dev("wt", "close", "-f", "two")
        self.wait_for(lambda: len(self.hc_live()) == 1, "it to end")

    def test_a_codex_title_is_a_whole_field_that_is_a_name_and_not_the_project(self):
        names = {"# fix", "# fix | it", "\U0001f680 launch it", "Fix | the login", "Fix", "homelab", "master", "Fix CI", "power-board: fix it", "A long one that Codex cuts short somewhere",
                 "A long one that is cut short...", "A long one that is cut short by Codex"}
        for title, places, found in (
                ("Fix CI | homelab", ("homelab",), "Fix CI"), ("homelab | Fix CI", ("homelab",), "Fix CI"),
                ("# fix | b", ("b",), "# fix"), ("\u280b # fix | b", ("b",), "# fix"), ("# fix | it | b", ("b",), "# fix | it"),
                ("\U0001f680 launch it | b", ("b",), "\U0001f680 launch it"), ("\u280b Fix | the login | b", ("b",), "Fix | the login"),
                ("gpt | Fix | b | the login", ("b",), "Fix"),
                ("homelab", ("homelab",), ""), ("\u280b homelab", ("homelab",), ""), ("homelab | homelab", ("homelab",), "homelab"),
                ("\u280b homelab | homelab", ("homelab",), "homelab"), ("homelab | rev3", ("rev3", "homelab"), "homelab"),
                ("Fix CI | master | homelab", ("homelab",), ""), ("Fix CI now | homelab", ("homelab",), ""), ("x | y", (), ""),
                ("[ ! ] Action Required | gpt | power-board: fix it | b", ("b",), "power-board: fix it"),
                ("A long one that Codex cuts... | b", ("b",), "A long one that Codex cuts\u2026"),
                ("A long one that is cut short... | b", ("b",), "A long one that is cut short\u2026"),
                ("Fix CI | a-very-long-folder-name-cut-...", ("a-very-long-folder-name-cut-short",), "Fix CI")):
            self.assertEqual(found, codex_on_screen(title, names, places), title)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_a_codex_has_loaded_what_it_has_locked_itself(self):
        folder = self.root / "codex/thread-writer-locks"
        folder.mkdir(parents=True)
        at = {}
        for name in ("ours", "both", "anothers", "elsewhere"):
            (folder / f"{name}.lock").write_text("")
            at[name] = f"{lock_device(folder)}:{(folder / f'{name}.lock').stat().st_ino}"
        self.assertRegex(at["ours"], "^[0-9a-f]{2,}:[0-9a-f]{2,}:[0-9]+$")
        with (folder / "ours.lock").open() as file:  # As the system has it.
            fcntl.flock(file, fcntl.LOCK_EX)
            self.assertIn(f"{at['ours']} ", Path("/proc/locks").read_text())

        def reading(what):
            """The module, for which files say what what(path) gives, or what they do say."""
            class Reads(type(Path())):
                def read_text(self, *more, **given):
                    return what(str(self)) or super().read_text(*more, **given)
            return fresh("common.names", Path=Reads, os=but(os, environ={**os.environ, "CODEX_HOME": str(folder.parent)}))

        self.assertEqual("", reading(lambda path: "pos:\t0\n").lock_device(folder))  # Where the system does not tell the mount.
        locks = "".join(f"{n}: FLOCK  ADVISORY  {way} {pid} {where} 0 EOF\n" for n, (way, pid, where) in enumerate((
            ("WRITE", 7, at["ours"]), ("READ", 7, at["both"]), ("READ", 8, at["both"]), ("WRITE", 8, at["anothers"]),
            ("WRITE", 7, "ff:ff:" + at["elsewhere"].rpartition(":")[2]))))
        loaded = reading(lambda path: locks if path == "/proc/locks" else "").codex_loaded(7)
        self.assertEqual(({"ours", "both"}, {"anothers"}), loaded[1:])

    def test_the_id_in_a_codex_title_says_which_session_it_shows_and_is_in_no_name(self):
        ids = {kind: f"01a2cb69-c82{n}-75d0-87e1-3f28bda4325{n}" for n, kind in enumerate(("user", "side", "odd", "other", "new"))}
        home = self.home / ".codex"
        for kind, own in ids.items():
            self.write(f".codex/thread-writer-locks/{own}.lock")
            if kind != "new":
                source = {"side": "tui_side_chat", "odd": "something"}.get(kind, "user")
                self.write(f".codex/sessions/2026/12/31/rollout-2026-12-31T09-00-00-{own}.jsonl",
                           {"type": "session_meta", "payload": {"id": own, "source": "cli", "thread_source": source}})
        self.write(".codex/session_index.jsonl", *({"id": own, "thread_name": "One name"} for own in ids.values()))
        # Where nothing tells what a process has loaded, as on macOS; and where another has one of them.
        module = fresh("common.names", codex_home=lambda: home, codex_loaded=lambda pid: (home, set(), {ids["other"]}))
        for kind, why in (("user", ""), ("new", ""), ("side", "side"), ("odd", "kind"), ("other", "elsewhere")):
            title = f"One name | proj | {ids[kind][:29]}..."
            self.assertEqual(("" if why else ids[kind], "One name", why), module.Titles().of_codex("1", title, "proj/one", {}), kind)
        self.assertEqual("none", module.Titles().of_codex("1", "One name | proj", "proj/one", {})[2])

    def test_a_claude_title_is_found_however_far_back_and_read_on_from_there(self):
        titles, big = Titles(), {"type": "user", "message": "x" * 700000}
        log = self.write("a.jsonl", {"type": "custom-title", "customTitle": "Given"}, big, {"type": "ai-title", "aiTitle": "Made"}, big)
        self.assertEqual("Given", titles.transcript(log))
        log = self.write("b.jsonl", big, {"type": "ai-title", "aiTitle": "Made"}, big, big)
        self.assertEqual("Made", titles.transcript(log))
        with log.open("rb+") as file:  # What was read is not read again.
            file.write(b"\0" * 100000)
        half = json.dumps({"type": "ai-title", "aiTitle": "Made again"})
        for text, title in ((half[:20], "Made"), (half[20:] + "\n", "Made again"), (json.dumps(big) + "\n", "Made again"),
                            (json.dumps({"type": "custom-title", "customTitle": "Given"}) + "\n", "Given"), (half + "\n", "Given")):
            with log.open("a") as file:
                file.write(text)
            self.assertEqual(title, titles.transcript(log))
        self.write("b.jsonl", {"type": "ai-title", "aiTitle": "Of another"})
        self.assertEqual("Of another", titles.transcript(log))
        self.assertEqual("", titles.transcript(self.home / "none.jsonl"))

    def test_an_agent_without_a_pane_is_attached_again_by_the_name_shown(self):
        self.start("one")
        self.sh("tmux", "kill-window", "-t", f"={self.full('proj/one')}:1")
        self.say("dev-claude-1", "title Fix the login")
        self.shows("proj-claude-fix-the-login")
        self.assertIn("proj-claude-one-1", self.dev("__attach", "proj-claude-one-1", ok=False))
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/one"),
                f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __attach proj-claude-fix-the-login", "Enter")
        self.wait_for(lambda: "got: title Fix the login" in self.sh("tmux", "capture-pane", "-p", "-t", self.pane_of("proj/one")).stdout, "its screen")

    def test_an_agent_that_waits_for_another_to_start_says_so(self):
        self.start("one")
        with (self.home / ".local/share/dev-cli/locks/agents").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.dev("wt", "open", "two")
            pane = self.pane_of("proj/two")
            self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __agent claude", "Enter")
            self.wait_for(lambda: "waiting for another agent to start" in self.sh("tmux", "capture-pane", "-p", "-t", pane).stdout, "the message")
        self.shows("proj-claude-one-1", "proj-claude-two-1")

    def test_only_an_agents_own_program_is_taken_for_it(self):
        for line, kind in (("claude --resume x", "claude"), ("/opt/bin/codex-x86_64-unknown-linux-musl", "codex"), ("node /usr/lib/codex.js", "codex"),
                           ("python3 /tmp/bin/agy", "agy"), ("/home/x/.local/bin/cursor-agent", "cursor"),
                           ("node /home/x/.local/share/cursor-agent/versions/1/index.js", "cursor"), ("bash claude-ping.sh", ""),
                           ("nodejs --max-old-space-size=9 -r /x/y.js /usr/bin/claude -c", "claude"), ("node -r claude", ""), ("node", ""),
                           ("node /x/@anthropic-ai/claude-code/cli.js", "claude"), ("/home/x/.local/share/claude/versions/2.1.358 -c", "claude"),
                           ("python3 claude-ping.py", ""), ("/x/opencode-ai/bin/.opencode -s x", "opencode"), ("ls .opencode", ""), ("/x/.claude", ""), ("/usr/share/cursor/cursor --type=utility", ""), ("vim codex", ""), ("", "")):
            self.assertEqual(kind, kind_in(line.split()), line)
        for line, server in (("codex app-server --listen unix://", True), ("node /x/codex -c a=b app-server", True), ("agy server", True),
                             ("codex --no-daemon the app-server crashed", False), ("codex", False), ("claude server", False),
                             ("bash -c dev web share codex app-server", False)):
            self.assertEqual(server, serves(line.split()), line)

    def test_only_a_run_with_a_screen_is_an_agent(self):
        for line, without in (("claude", False), ("claude -c", False), ("claude -p", True), ("claude -cp x", True), ("claude mcp list", True),
                              ("claude --resume mcp", False), ("claude --model mcp", False), ("claude --add-dir a mcp -c", False),
                              ("claude --append-system-prompt -p", False), ("claude fix -p", True), ("claude -- mcp", False),
                              ("claude fix mcp", False), ("claude --model=opus -p", True), ("claude --debug -p", True),
                              ("codex --profile debug", False), ("codex -p exec", False), ("codex -pexec", False), ("codex -c a=b exec fix", True),
                              ("codex fix exec", False), ("codex resume --last", False), ("codex app-server", True), ("codex -V", True),
                              ("agy --prompt x", True), ("agy -i server", False), ("agy server", True), ("opencode run x", True),
                              ("cursor --print", True), ("none -p", False)):
            kind, *args = line.split()
            self.assertEqual(without, headless(kind, args), line)
        self.assertFalse(headless("claude", ["what does -p do, and mcp?"]))

    def attaching(self, name):
        """The command that puts a second terminal on the agent."""
        (self.root / "attach.sh").write_text(f"PATH={self.root / 'bin'}:$PATH; export PATH; {sys.executable} {DEV} __attach {name}; true\n")
        return f"sh {self.root}/attach.sh"

    def run_with(self, line):
        """How many processes run a program of this test's bin whose command line there is line."""
        return len(self.sh("pgrep", "-f", f"{self.root}/bin/{line}", check=False).stdout.split())

    def test_an_agent_shown_in_another_session_is_its_own_sessions_also_once_that_is_closed(self):
        agent = self.start("one")
        self.dev("wt", "open", "two")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/one')}")
        self.type_in_new_window("proj/two", self.attaching(agent))
        self.wait_for(lambda: self.run_with(f"herdr-core attach {agent}") == 1, "the attachment")
        rows = self.ls()
        self.assertEqual("no session claude: idle", rows["proj/one"]["state"])
        self.assertNotIn("claude: idle", rows["proj/two"]["state"])
        for command in ("rm", "close"):
            self.assertIn("proj-claude-one-1  idle", self.dev("wt", command, "one", ok=False))
        self.dev("wt", "close", "-f", "two")
        self.assertEqual([agent], [t["name"] for t in self.hc_live()])
        log = self.home / ".local/share/dev-cli/agents.jsonl"
        self.assertEqual({"proj/one"}, {json.loads(line)["worktree"] for line in log.read_text().splitlines()})
        # What it shares is on its own page, wherever it runs dev.
        self.say(agent, f"run {sys.executable} {DEV} web share .dev/agent_env.txt")
        self.wait_for((self.wt("one") / ".dev/ran_0.txt").exists, "dev web share")
        self.assertEqual("claude", self.shared(self.wt("one"))[0]["from"])
        self.dev("wt", "close", "-f", "one")
        self.assertEqual([], self.hc_live())

    def test_the_agents_of_a_renamed_repository_go_with_its_session(self):
        self.dev("wt", "open", "main")
        (self.main / ".dev").mkdir(exist_ok=True)
        self.start_agent(self.pane_of("proj"))
        self.dev("repo", "name", "other")
        self.assertIn("claude: idle", self.ls()["other"]["state"])
        self.assertIn("claude", self.dev("wt", "close", "main", ok=False))
        self.sh("tmux", "kill-session", "-t", f"={self.full('other')}")
        self.assertEqual("no session claude: idle", self.ls()["other"]["state"].replace("changed ", ""))

    def test_a_name_that_could_not_be_set_everywhere_is_said_and_set_the_next_time(self):
        self.dev("wt", "open", "main")
        (self.main / ".dev").mkdir(exist_ok=True)
        self.start_agent(self.pane_of("proj"))
        gone, ends = self.start("gone"), self.start("ends")
        for branch in ("gone", "ends"):  # Outside dev, so that the agents run on without session and worktree.
            self.sh("tmux", "kill-session", "-t", f"={self.full(f'proj/{branch}')}")
            self.git("worktree", "remove", "-f", "-f", str(self.wt(branch)))
        archive = self.home / ".local/share/dev-cli/archive"
        (archive / "proj/feat").mkdir(parents=True)
        # As herdr-core ends an agent, or gives another error, when it is to be given its new session.
        code = f"""if True:
            import subprocess, sys
            from common import agents
            real = agents.hc_call
            def call(method, *more, **given):
                if method == "terminal.label" and given["terminal"] == {ends!r}:
                    real("terminal.kill", terminal={ends!r})
                if method == "terminal.label" and given["terminal"] == {gone!r}:
                    raise agents.HcDown()
                return real(method, *more, **given)
            agents.hc_call = call
            from cli.main import start
            sys.argv = ["dev", "repo", "name", "other"]
            start()
            """
        said = self.sh(sys.executable, "-c", code, cwd=self.main, env={"PYTHONPATH": str(DEV.parent)}, check=False)
        self.assertEqual(1, said.returncode, said.stderr)
        self.assertNotIn("Traceback", said.stderr)
        self.assertIn(f"the agent {gone} could not be moved", said.stderr)
        self.assertNotIn(ends, said.stderr)
        self.assertEqual({"other", "proj/gone"}, {t["labels"]["dev.session"] for t in self.hc_live()})
        self.assertEqual((True, False, True), (self.has_session("other"), (archive / "proj").exists(), (archive / "other/feat").exists()))
        # Until it is done, no other checkout gets the name.
        self.sh("git", "clone", "-q", "origin.git", "second/proj")
        self.assertIn("proj is the name of another checkout", self.dev("repo", "name", "proj", cwd=self.root / "second/proj", ok=False))
        self.dev("repo", "name", "other")
        self.assertEqual({"other", "other/gone"}, {t["labels"]["dev.session"] for t in self.hc_live()})
        self.assertEqual("", self.dev("repo", "name", "other"))
        self.assertIn("is now proj", self.dev("repo", "name", "proj", cwd=self.root / "second/proj"))

    def test_a_session_that_may_be_of_another_checkout_with_the_same_names_is_left(self):
        self.git("config", "dev.name", "my-app")
        self.dev("wt", "open", "main")
        self.dev("wt", "open", "feat")
        folder = self.home / ".local/share/dev-cli/worktrees/my-app/feat"
        agent = self.start_agent(self.pane_of("my-app/feat"))
        self.git("worktree", "remove", "-f", "-f", str(folder))
        second = self.root / "second"
        self.sh("git", "clone", "-q", "origin.git", "second")
        self.git("config", "dev.name", "my.app", where=second)  # By hand, as dev gives no two such names.
        (self.home / ".local/share/dev-cli/names/my.app").write_text(f"{second}\n")
        for _ in range(2):
            said = self.dev("repo", "name", "third", cwd=second, ok=False)
            self.assertIn(f"{self.full('my-app/feat')} may be of {self.main}", said)
            self.assertIn(f"the agent {agent} may be of {self.main}", said)
            self.assertEqual("my-app/feat", self.hc_live()[0]["labels"]["dev.session"])
            self.assertTrue((self.home / ".local/share/dev-cli/names/my.app").exists())
        self.dev("wt", "close", "-f", "feat")
        self.assertIn("is now third", self.dev("repo", "name", "third", cwd=second))
        self.assertFalse((self.home / ".local/share/dev-cli/names/my.app").exists())

    def test_a_session_of_a_moved_checkout_with_the_same_names_is_left(self):
        self.git("config", "dev.name", "my-app")
        self.dev("wt", "open", "main")
        self.dev("wt", "open", "feat")
        self.start_agent(self.pane_of("my-app/feat"))
        second = self.root / "second"
        self.sh("git", "clone", "-q", "origin.git", "second")
        self.git("config", "dev.name", "my.app", where=second)
        (self.home / ".local/share/dev-cli/names/my.app").write_text(f"{second}\n")
        self.main.rename(self.root / "moved")  # Its worktree no longer finds it, and nothing ran in it since.
        said = self.dev("repo", "name", "third", cwd=second, ok=False)
        self.assertIn(f"{self.full('my-app/feat')} may be of {self.main}", said)
        self.assertTrue(self.has_session("my-app") and self.has_session("my-app/feat"))
        self.assertEqual("my-app/feat", self.hc_live()[0]["labels"]["dev.session"])

    def test_a_session_of_a_checkout_that_was_inside_this_one_is_left(self):
        self.sh("git", "clone", "-q", str(self.root / "origin.git"), str(self.main / "my-app"))
        (self.main / "my-app/.dev").mkdir()
        self.dev("wt", "open", "main", cwd=self.main / "my-app")
        self.start_agent(self.pane_of("my-app"))
        (self.main / "my-app").rename(self.root / "moved")
        self.git("config", "dev.name", "my.app")
        (self.home / ".local/share/dev-cli/names/my.app").write_text(f"{self.main}\n")
        self.assertIn(f"{self.full('my-app')} may be of {self.main / 'my-app'}", self.dev("repo", "name", "third", ok=False))
        self.assertTrue(self.has_session("my-app"))
        self.assertEqual("my-app", self.hc_live()[0]["labels"]["dev.session"])

    def test_a_name_that_could_not_be_recorded_is_the_next_time(self):
        self.dev("wt", "open", "main")
        names = self.home / ".local/share/dev-cli/names"
        code = """if True:
            import sys
            from cli import main, worktrees
            real = worktrees.record
            def record(checkout, name):
                if name == "other":
                    raise OSError(28, "No space left on device")
                real(checkout, name)
            worktrees.record = record
            sys.argv = ["dev", "repo", "name", "other"]
            main.start()
            """
        failed = self.sh(sys.executable, "-c", code, cwd=self.main, env={"PYTHONPATH": str(DEV.parent)}, check=False)
        self.assertIn("No space left", failed.stderr)
        self.assertIn("is now other", self.dev("repo", "name", "other"))
        self.assertEqual(["other"], [file.name for file in names.iterdir()])
        self.assertEqual("other\n", self.dev("repo", "name"))

    def test_the_last_title_of_an_agent_is_kept_but_not_each_of_many(self):
        self.start("one")
        log = self.home / ".local/share/dev-cli/agents.jsonl"
        kept = lambda: [json.loads(line).get("title") for line in log.read_text().splitlines()]
        first, second = "Move the gauge connector to the left", "Move the gauge connector to the right side"
        self.say("dev-claude-1", f"title {first}")
        self.shows("proj-claude-move-the-gauge-connector-to")
        self.assertEqual(first, kept()[-1])
        self.say("dev-claude-1", f"title {second}")
        self.wait_for(lambda: self.hc_live()[0]["title"] == second, "the title")
        lines = len(kept())
        self.listed()
        self.assertEqual(lines, len(kept()))  # Within a minute.
        log.write_text(re.sub(r'"time": "\d+', '"time": "2020', log.read_text()))
        self.listed()
        self.listed()
        self.assertEqual([lines + 1, second], [len(kept()), kept()[-1]])

    def test_only_agents_you_opened_are_listed_and_each_once(self):
        self.start("one")
        self.named_sleeper(self.root / "codex-linux")
        (self.root / "council.sh").write_text(f"python3 {self.root}/bin/claude -p 'look at it'\n")
        (self.root / "bin/claude").write_text("import time\ntime.sleep(300)\n")
        for command in (self.attaching("dev-claude-1"), f"{self.root}/codex-linux 300", f"sh {self.root}/council.sh", "sleep 300"):
            self.type_in_new_window("proj/one", command)
        self.wait_for(lambda: self.run_with("herdr-core attach dev-claude-1") == 2, "the second attachment")
        self.wait_for(lambda: self.run_with("claude -p look at it"), "the headless run")
        # On macOS sh becomes the shell it stands for, bash say.
        self.wait_for(lambda: re.fullmatch(r"busy: \w*sh, sleep claude: idle codex: unknown", self.ls()["proj/one"]["state"]), "each once")
        said = self.dev("wt", "close", "one", ok=False)
        for line in ("1.0  proj-claude-one-1  idle", "3.0  codex  unknown", f"4.0  sh {self.root}/council.sh", "5.0  sleep 300"):
            self.assertEqual(1, sum(one.partition(",")[0] == line for one in said.splitlines()), said)
        self.assertEqual(5, len(said.splitlines()), said)

    def test_an_agent_shown_in_another_session_stays_its_own_sessions(self):
        self.start("one")
        self.dev("wt", "open", "two")
        self.type_in_new_window("proj/two", self.attaching("dev-claude-1"))
        self.wait_for(lambda: "busy" in self.ls()["proj/two"]["state"], "the attachment")
        self.assertEqual(["claude: idle", False], [self.ls()["proj/one"]["state"], "claude: idle" in self.ls()["proj/two"]["state"]])
        self.dev("wt", "close", "-f", "two")
        self.assertEqual(1, len(self.hc_live()))

    def test_codex_runs_without_the_server_its_sessions_share(self):
        self.start("one", "codex")
        self.assertEqual(["--no-daemon"], [t["argv"][1] for t in self.hc_live()])

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_the_program_a_script_runs_is_the_agent(self):
        (self.root / "bin/codex").rename(self.root / "codex")
        (self.root / "bin/codex").write_text(f"#!{sys.executable}\nimport subprocess, sys\nsubprocess.run(['{self.root}/codex', *sys.argv[1:]])\n")
        (self.root / "bin/codex").chmod(0o755)
        self.start("one", "codex")
        self.write(".codex/session_index.jsonl", {"id": CODEX_ID, "thread_name": "My own"})
        self.say("dev-codex-1", f"open {self.write(f'.codex/thread-writer-locks/{CODEX_ID}.lock')}")
        self.shows("proj-codex-my-own")

    def test_a_title_becomes_a_short_part_of_a_name(self):
        for title, slug in (("Move the gauge connector", "move-the-gauge-connector"), ("Caf\u00e9: fix #12!", "caf\u00e9-fix-12"),
                            ("Cafe\u0301", "caf\u00e9"), ("Gr\u00f6\u00dfe pr\u00fcfen", "gr\u00f6\u00dfe-pr\u00fcfen"),
                            ("\u6f22\u5b57", "\u6f22\u5b57"), ("\u0939\u093f\u0928\u094d\u0926\u0940", "\u0939\u093f\u0928\u094d\u0926\u0940"),
                            ("naming_test-1", "naming-test-1"), ("\U0001f680 !?", ""), ("one two three four five six", "one-two-three-four-five"),
                            ("x" * 90, "x" * 40)):
            self.assertEqual(slug, title_slug(title))

    def test_a_name_is_short_where_its_repository_and_kind_are_said(self):
        for name, short in (("proj-codex-fix-it", "fix-it"), ("proj-codex-v2_probes-1", "v2_probes-1"), ("proj-claude-fix-it", "proj-claude-fix-it"),
                            ("other-codex-fix-it", "other-codex-fix-it"), ("dev-codex-7", "dev-codex-7")):
            self.assertEqual(short, short_name(name, "codex", "proj/v2_probes"))
        self.assertEqual("dev-codex-7", short_name("dev-codex-7", "codex", "dev/a"))  # That in herdr-core.
        self.assertEqual("a-1", short_name("dev-codex-a-1", "codex", "dev/a"))

    def test_no_two_agents_are_shown_alike(self):
        def shown(*agents):
            return [*shown_names([(session, {"kind": "codex", "title": title, "ref": ref}, first)
                                  for session, title, ref, first in agents]).values()]

        names = shown(("proj/a", "fix", "dev-codex-7", "proj-codex-a-1"), ("proj/b", "Fix", "dev-codex-8", "proj-codex-b-1"),
                      ("proj/c", "fix 7", "dev-codex-9", "proj-codex-c-1"), ("proj/a", "", "dev-codex-10", "proj-codex-a-2"),
                      ("proj/c", "a 2", "dev-codex-11", "proj-codex-c-2"))
        self.assertEqual(5, len(set(names)), names)
        self.assertEqual(4, len({name.casefold() for name in shown(
            ("p", "Fix", "dev-codex-1", "f"), ("p", "fix", "dev-codex-2", "f"), ("p", "Fix 1", "dev-codex-3", "f"),
            ("p", "Fix 1 3", "dev-codex-4", "f"))}))
        # Nor as the name another has in herdr-core.
        self.assertEqual(["dev-codex-main-1"], shown(("dev", "3", "dev-codex-9", "dev-codex-main-1")))


if __name__ == "__main__":
    unittest.main()
