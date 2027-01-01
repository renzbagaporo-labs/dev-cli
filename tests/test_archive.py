"""What dev wt rm archives of a worktree and dev wt open <branch> restores: .dev/ and the agent sessions run there."""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import time
import unittest
from urllib.parse import quote

from support import DevCase


class ArchiveTests(DevCase):
    def test_rm_archives_what_a_dev_link_into_the_worktree_holds(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        with (self.main / ".git/info/exclude").open("a") as exclude:
            exclude.write(".scratch/\n")
        (wt / ".dev").rename(wt / ".scratch")
        (wt / ".scratch/notes/draft.md").write_text("keep")
        (wt / ".dev").symlink_to(".scratch")
        self.dev("wt", "rm", "feat")
        [archived] = self.archives()
        self.assertFalse(archived.is_symlink())
        self.assertEqual("keep", (archived / "notes/draft.md").read_text())

    def test_a_session_kept_in_two_folders_is_listed_once_with_the_later_copy(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        name = re.sub("[^A-Za-z0-9]", "-", str(wt))
        for folder, text, when in ((name, "later", 2e9), (f"{name}-sub", "earlier", 1e9)):
            self.write(f".claude/projects/{folder}/c9.jsonl", {"cwd": str(wt), "said": text})
            os.utime(self.home / f".claude/projects/{folder}/c9.jsonl", (when, when))
        self.dev("wt", "rm", "feat")
        sessions = self.archives()[0] / "sessions"
        self.assertEqual(1, (sessions / "index.txt").read_text().count("claude --resume c9"))
        self.assertIn("later", (sessions / "claude/c9.jsonl").read_text())

    def test_rm_leaves_the_folder_a_dev_link_names(self):
        shared = self.root / "shared-dev"
        (shared / "tmp/build").mkdir(parents=True)
        (shared / "tmp/build/big.o").write_text("x")
        (shared / "notes").mkdir()
        (shared / "notes/n.md").write_text("n")
        self.dev("wt", "open", "feat")
        self.agent_sessions(self.wt("feat"))
        shutil.rmtree(self.wt("feat") / ".dev")
        (self.wt("feat") / ".dev").symlink_to(shared)
        self.assertIn(f"a link to {shared}, which is left as it is", self.dev("wt", "rm", "feat"))
        self.assertTrue((shared / "tmp/build/big.o").exists())
        [archived] = self.archives()
        self.assertFalse(archived.is_symlink())
        self.assertEqual("n", (archived / "notes/n.md").read_text())
        self.assertFalse((archived / "tmp").exists())
        # The sessions go to the archive only.
        self.assertIn("claude --resume c1", (archived / "sessions/index.txt").read_text())
        self.assertFalse((shared / "sessions").exists())

    def test_rm_twice_in_a_second_keeps_both_archives(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/notes/n.md").write_text("new")
        # Archives of this second and the next ones, as dev wt rm in them would have made.
        folder = self.home / ".local/share/dev-cli/archive/proj/feat"
        now = time.time()
        made = [folder / time.strftime("%Y%m%d-%H%M%S", time.localtime(now + n)) for n in range(60)]
        for archive in made:
            archive.mkdir(parents=True)
        self.dev("wt", "rm", "feat")
        self.assertTrue(all(archive.is_dir() and not any(archive.iterdir()) for archive in made))
        [new] = [archive for archive in self.archives() if archive not in made]
        self.assertRegex(new.name, r"-\d$")
        self.assertEqual("new", (new / "notes/n.md").read_text())

    def test_rm_never_writes_through_a_gitignore_that_is_a_link(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        other = self.root / "other-file"
        other.write_text("[user]\n")
        (wt / ".dev/.gitignore").unlink()
        (wt / ".dev/.gitignore").symlink_to(other)
        self.claude_session(wt, "c1", wt)
        self.dev("wt", "rm", "feat")
        self.assertEqual("[user]\n", other.read_text())

    def test_rm_of_a_linked_dev_keeps_its_earlier_sessions_and_this_ones(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        shared = self.root / "shared"
        shutil.move(str(wt / ".dev"), shared)
        (wt / ".dev").symlink_to(shared)
        (shared / "sessions").mkdir()
        (shared / "sessions/index.txt").write_text("2020-01-01 00:00  claude --resume old\n")
        self.claude_session(wt, "new1", wt)
        self.dev("wt", "rm", "feat")
        [archived] = self.archives()
        index = (archived / "sessions/index.txt").read_text()
        self.assertIn("claude --resume old", index)
        self.assertIn("claude --resume new1", index)

    def test_rm_keeps_a_linked_devs_sessions_it_cannot_copy(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        with (self.main / ".git/info/exclude").open("a") as exclude:
            exclude.write(".scratch/\n")
        (wt / ".dev").rename(wt / ".scratch")
        (wt / ".dev").symlink_to(".scratch")
        saved = wt / ".scratch/sessions/keep.txt"
        saved.parent.mkdir()
        saved.write_text("only copy")
        saved.chmod(0)
        self.addCleanup(saved.chmod, 0o600)
        self.assertIn("nothing is removed", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(saved.exists())
        self.assertTrue(wt.is_dir())

    # dev wt rm

    def test_rm_archives_dev_without_tmp_and_dev_restores_it(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / ".dev/notes/n.md").write_text("note")
        (wt / ".dev/tmp/build").write_text("build")
        (wt / "a.txt").write_text("a")
        self.dev("web", "share", "a.txt", "--from", "codex", cwd=wt)
        (wt / "a.txt").unlink()
        [shared] = self.shared(wt)
        out = self.dev("wt", "rm", "feat")
        self.assertIn("deleted branch feat", out)
        self.assertNotIn("agent session", out)
        self.assertFalse(wt.exists())
        self.assertIsNone(self.entry(wt))
        self.assertFalse(self.has_session("proj/feat"))
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertEqual("note", (archived / "notes/n.md").read_text())
        self.assertEqual("a", (archived / "share" / shared["file"]).read_text())
        self.assertFalse((archived / "tmp").exists())
        # No agent ran in it, so no sessions folder either.
        self.assertFalse((archived / "sessions").exists())
        self.dev("wt", "open", "feat")
        self.assertEqual("note", (wt / ".dev/notes/n.md").read_text())
        self.assertEqual([shared], self.shared(wt))
        self.assertEqual("a", (wt / ".dev/share" / shared["file"]).read_text())
        self.assertEqual([], list((self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()))

    def agent_sessions(self, wt):
        """A claude, a codex, an agy and an opencode session run in wt and two grok sessions, each CLI's
        subagent session there, and a codex, a grok, an agy and an opencode session run elsewhere."""
        claude = self.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(wt))
        (claude / "c1/subagents").mkdir(parents=True)
        (claude / "c1.jsonl").write_text("{}\n")
        (claude / "c1/subagents/agent-a.jsonl").write_text("{}\n")
        day = self.home / ".codex/sessions/2026/11/14"
        day.mkdir(parents=True)
        for name, cwd, parent in (("x1", wt / "sub", None), ("x2", self.main, None), ("x3", wt, "x1"), ("x4", wt, None)):
            source = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}} if parent else "cli"
            (day / f"rollout-2026-11-14T10-00-00-{name}.jsonl").write_text(json.dumps(
                {"type": "session_meta", "payload": {"id": name, "cwd": str(cwd), "parent_thread_id": parent,
                                                     "source": source, **({"thread_source": "memory_consolidation"} if name == "x4" else {})}})
                + "\n")
        for folder, sid in ((wt, "g1"), (wt / "sub", "g2"), (self.main, "g3"), (f"{wt}x", "g4")):
            grok = self.home / ".grok/sessions" / quote(str(folder), safe="") / sid
            (grok / "subagents/g9").mkdir(parents=True)
            (grok / "summary.json").write_text("{}")
        agy = self.home / ".gemini/antigravity-cli"
        for folder in ("conversations", "annotations", "brain/a1/.system_generated"):
            (agy / folder).mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(agy / "conversation_summaries.db")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE conversation_summaries (conversation_id text, workspace_uris text, "
                       "parent_conversation_id text)")
            for cid, folder, parent in (("a1", wt, ""), ("a2", self.main, ""), ("a3", wt, "a1")):
                db.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                           (cid, json.dumps([f"file://{quote(str(folder))}"]), parent))
                with contextlib.closing(sqlite3.connect(agy / f"conversations/{cid}.db")) as conv:
                    conv.execute("PRAGMA journal_mode=WAL")
                    conv.execute("CREATE TABLE steps (n integer)")
                    conv.commit()
            db.commit()
        (agy / "annotations/a1.pbtxt").write_text("note")
        (agy / "brain/a1/.system_generated/m.json").write_text("{}")
        opencode = self.home / ".local/share/opencode"
        opencode.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(opencode / "opencode.db")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE session (id text, parent_id text, directory text, time_updated integer)")
            for sid, folder, parent in (("ses_o1", wt, None), ("ses_o2", self.main, None),
                                        ("ses_o3", wt / "sub", "ses_o1"), ("ses_o4", f"{wt}x", None)):
                db.execute("INSERT INTO session VALUES (?, ?, ?, ?)", (sid, parent, str(folder), 1794629476398))
            db.commit()
        fake = self.root / "bin/opencode"
        # Like opencode, it writes beside the database it reads: the copy dev points it at.
        fake.write_text('#!/bin/sh\n[ "$1 $2" = "export --pure" ] || exit 2\n'
                        'touch "$XDG_DATA_HOME/opencode/opencode.db-wal" "$XDG_DATA_HOME/opencode/opencode.db-shm"\n'
                        'printf \'{"info": {"id": "%s"}}\\n\' "$3"\n')
        fake.chmod(0o755)
        return claude

    def store_files(self):
        """Every file under the agents' stores, with its size and modification time."""
        stores = [self.home / d for d in (".claude", ".codex", ".grok", ".gemini", ".local/share/opencode")]
        return {str(f): (f.stat().st_size, f.stat().st_mtime_ns)
                for d in stores for f in d.rglob("*") if f.is_file()}

    def test_an_archive_that_names_no_branch_is_for_whoever_has_the_folders_name_but_after_its_own(self):
        saved = self.home / ".local/share/dev-cli/archive/proj/ui_nav"
        for time_, of in (("20260101-000000", "ui/nav"), ("20260102-000000", None), ("20260103-000000", "ui_nav")):
            (saved / time_ / "notes").mkdir(parents=True)
            (saved / time_ / "notes/a.md").write_text(time_)
            if of:
                (saved / time_ / ".branch").write_text(of)
        for first, says in (("20260101-000000", "\n"), ("20260102-000000", ", which does not say of which branch it is\n")):
            self.assertIn(f"restored .dev/ from {saved / first}{says}", self.dev("wt", "open", "ui/nav"))
            self.assertEqual(first, (self.wt("ui_nav") / ".dev/notes/a.md").read_text())
            shutil.move(str(self.wt("ui_nav") / ".dev"), self.root / first)
            self.dev("wt", "rm", "ui/nav")
        self.assertEqual(["20260103-000000"], [p.name for p in saved.iterdir()])

    def test_the_branchs_own_archive_goes_before_a_later_one_of_another_branch_in_its_folder(self):
        saved = self.home / ".local/share/dev-cli/archive/proj/ui_nav"
        for time_, of in (("20260101-000000", "ui/nav"), ("20260102-000000", "")):
            (saved / time_ / "notes").mkdir(parents=True)
            (saved / time_ / ".branch").write_text(of)
        self.assertIn(f"restored .dev/ from {saved}/20260101-000000\n", self.dev("wt", "open", "ui/nav"))

    def test_an_archive_goes_along_with_a_branch_whose_new_name_has_the_same_folder(self):
        saved = self.home / ".local/share/dev-cli/archive/proj/ui_nav"
        self.dev("wt", "open", "ui/nav")
        for time_, of in (("20260101-000000", "ui/nav"), ("20260102-000000", "ui-nav")):
            (saved / time_).mkdir(parents=True)
            (saved / time_ / ".branch").write_text(of)
        self.dev("wt", "rename", "ui/nav", "ui_nav")
        self.assertEqual({"20260101-000000": "ui_nav", "20260102-000000": "ui-nav"}, {p.name: (p / ".branch").read_text() for p in saved.iterdir()})

    def test_a_branch_file_of_yours_is_not_written_through_or_over(self):
        self.dev("wt", "open", "feat")
        dev, yours = self.wt("feat") / ".dev", self.home / "yours"
        yours.write_text("mine")
        for make in (lambda file: file.symlink_to(yours), lambda file: file.write_text("my own")):
            make(dev / ".branch")
            self.dev("wt", "rm", "feat")
            [archive] = self.archives()
            self.assertEqual(("mine", "feat"), (yours.read_text(), (archive / ".branch-of-dev").read_text()))
            self.assertRegex(self.dev("wt", "open", "feat"), r"restored \.dev/ from \S+\n")
            self.assertEqual((True, False), (os.path.lexists(dev / ".branch"), (dev / ".branch-of-dev").exists()))
            kept = (dev / ".branch").read_text()
            (dev / ".branch").unlink()
        self.assertEqual("my own", kept)

    def test_a_dev_rm_that_cannot_move_dev_leaves_nothing_in_it(self):
        self.dev("wt", "open", "feat")
        dev = self.wt("feat") / ".dev"
        had = sorted(p.name for p in dev.iterdir() if p.name != "tmp")
        archive = self.home / ".local/share/dev-cli/archive/proj/feat"
        archive.mkdir(parents=True)
        archive.chmod(0o500)
        self.addCleanup(archive.chmod, 0o700)
        if os.access(archive, os.W_OK):
            self.skipTest("nothing is closed to root")
        self.dev("wt", "rm", "feat", ok=False)
        self.assertEqual(had, sorted(p.name for p in dev.iterdir() if p.name != "tmp"))

    def test_an_archive_is_given_to_the_branch_it_is_of_alone(self):
        saved = self.home / ".local/share/dev-cli/archive/proj/ui_nav"
        self.dev("wt", "open", "ui/nav")
        (self.wt("ui_nav") / ".dev/notes/a.md").write_text("of ui/nav")
        self.dev("wt", "rm", "ui/nav")
        [archive] = saved.iterdir()
        self.assertIn(f"dev: {archive} is the archive of ui/nav, whose worktree had the same folder name; it stays there", self.dev("wt", "open", "ui_nav"))
        self.assertFalse((self.wt("ui_nav") / ".dev/notes/a.md").exists())
        # Its own stay apart too, also once it has another name.
        self.dev("wt", "rename", "ui_nav", "ui_bar")
        self.assertEqual([archive], [*saved.iterdir()])
        self.dev("wt", "rename", "ui_bar", "ui_nav")
        self.dev("wt", "rm", "ui_nav")
        self.assertEqual(2, len([*saved.iterdir()]))
        self.assertIn(f"restored .dev/ from {archive}\n", self.dev("wt", "open", "ui/nav"))
        self.assertEqual("of ui/nav", (self.wt("ui_nav") / ".dev/notes/a.md").read_text())
        self.assertFalse((self.wt("ui_nav") / ".dev/.branch").exists())
        # It goes along with the branch.
        self.dev("wt", "rm", "ui/nav")
        self.dev("wt", "open", "ui/nav")
        self.dev("wt", "rename", "ui/nav", "ui/menu")
        self.dev("wt", "rm", "ui/menu")
        self.assertIn("restored .dev/ from", self.dev("wt", "open", "ui/menu"))

    def test_rm_archives_the_agent_sessions_run_in_the_worktree(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        claude = self.agent_sessions(wt)
        before = self.store_files()
        out = self.dev("wt", "rm", "feat")
        # Nothing in the stores changes, SQLite's -wal and -shm files included, and the copies dev
        # read them from are gone.
        self.assertEqual(before, self.store_files())
        self.assertEqual([], list((self.home / ".local/share/dev-cli").glob(".db-*")))
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        sessions = archived / "sessions"
        self.assertIn(f"archived 6 agent session(s), with their subagents', to {sessions}", out)
        self.assertEqual(0o700, sessions.stat().st_mode & 0o777)
        index = (sessions / "index.txt").read_text()
        for command in ("claude --resume c1", "codex resume x1", "grok --resume g1", f"cd {wt / 'sub'} && grok --resume g2",
                        "agy --conversation a1", "opencode -s ses_o1"):
            self.assertIn(command, index)
        listed = [line for line in index.splitlines() if not line.startswith("#")]
        for line in listed[-5:]:
            self.assertIn(f"  {line}\n", out)
        self.assertNotIn(listed[0], out)
        self.assertIn(f"  and 1 more: {sessions / 'index.txt'}\n", out)
        self.assertEqual(f"dev: archived .dev/ to {archived}", out.splitlines()[-2])  # Before what went to stderr.
        for other in ("x2", "x3", "x4", "g3", "g4", "g9", "a2", "a3", "ses_o2", "ses_o3", "ses_o4"):
            # As a whole id: the test's temporary folder name may hold the letters.
            self.assertNotRegex(index, rf"\b{other}\b")
        self.assertTrue((sessions / "claude/c1.jsonl").exists())
        self.assertTrue((sessions / "claude/c1/subagents/agent-a.jsonl").exists())
        self.assertEqual(["rollout-2026-11-14T10-00-00-x1.jsonl", "rollout-2026-11-14T10-00-00-x3.jsonl",
                          "rollout-2026-11-14T10-00-00-x4.jsonl"],
                         sorted(p.name for p in (sessions / "codex").iterdir()))
        # Beside a database is its -wal when the store has one, as macOS's SQLite leaves it.
        self.assertEqual(["a1", "a1.db", "a1.pbtxt", "a3.db"],
                         sorted(p.name for p in (sessions / "agy").iterdir() if not p.name.endswith("-wal")))
        self.assertTrue((sessions / "agy/a1/.system_generated/m.json").exists())
        self.assertEqual(["g1", "g2"], sorted(p.name for p in (sessions / "grok").iterdir()))
        self.assertTrue((sessions / "grok/g1/subagents/g9").is_dir())
        with contextlib.closing(sqlite3.connect(sessions / "agy/a1.db")) as db:
            self.assertEqual([("steps",)], db.execute("SELECT name FROM sqlite_master").fetchall())
        self.assertEqual(["ses_o1.json", "ses_o3.json"], sorted(p.name for p in (sessions / "opencode").iterdir()))
        self.assertEqual({"info": {"id": "ses_o1"}}, json.loads((sessions / "opencode/ses_o1.json").read_text()))
        # Copied: each CLI still resumes from its own store.
        self.assertTrue((claude / "c1.jsonl").exists())

    def test_rm_warns_about_a_session_it_cannot_archive_and_archives_the_rest(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        (self.root / "bin/opencode").write_text("#!/bin/sh\necho 'no such session' >&2\nexit 1\n")
        out = self.dev("wt", "rm", "feat")
        self.assertIn("opencode: could not archive part of a session: no such session", out)
        self.assertIn("claude --resume c1", out)
        self.assertNotIn("opencode -s", out)
        self.assertFalse(wt.exists())

    def test_rm_keeps_listing_sessions_archived_before(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        claude = self.agent_sessions(wt)
        self.dev("wt", "rm", "feat")
        shutil.rmtree(claude)
        self.dev("wt", "open", "feat")
        self.assertIn("claude --resume c1", (wt / ".dev/sessions/index.txt").read_text())
        self.dev("wt", "rm", "feat")
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        index = (archived / "sessions/index.txt").read_text()
        self.assertIn("claude --resume c1", index)
        self.assertEqual(1, index.count("codex resume x1"))
        self.assertTrue((archived / "sessions/claude/c1.jsonl").exists())

    def claude_session(self, folder, sid, cwd):
        """A Claude Code transcript in the projects folder named for folder, recording cwd."""
        project = self.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder))
        project.mkdir(parents=True, exist_ok=True)
        (project / f"{sid}.jsonl").write_text('{"type": "summary"}\n' + json.dumps({"cwd": str(cwd)}) + "\n")

    def test_rm_archives_claude_sessions_of_folders_in_the_worktree_and_no_others(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.claude_session(wt / "sub", "c2", wt / "sub")
        # feat-1 and feat.1 make the same folder name as feat followed by -1.
        self.claude_session(f"{wt}-1", "c3", f"{wt}-1")
        self.claude_session(f"{wt}.1", "c4", f"{wt}.1")
        out = self.dev("wt", "rm", "feat")
        self.assertIn(f"cd {wt / 'sub'} && claude --resume c2", out)
        self.assertNotRegex(out, r"\bc3\b")
        self.assertNotRegex(out, r"\bc4\b")

    def test_rm_goes_on_when_the_sessions_cannot_be_archived(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        # A restored index.txt that is not a file.
        (wt / ".dev/sessions/index.txt").mkdir(parents=True)
        out = self.dev("wt", "rm", "feat")
        self.assertIn("the sessions are copied, but", out)
        self.assertFalse(wt.exists())
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertTrue((archived / "notes").is_dir())

    def test_a_worktree_without_dev_gets_a_whole_dev_back_with_its_sessions(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        shutil.rmtree(wt / ".dev")
        self.dev("wt", "rm", "feat")
        self.dev("wt", "open", "feat")
        for name in ("notes", "resources", "outputs", "tmp"):
            self.assertTrue((wt / ".dev" / name).is_dir(), name)
        self.assertIn("sessions/", (wt / ".dev/.gitignore").read_text())
        self.assertIn("claude --resume c1", (wt / ".dev/sessions/index.txt").read_text())

    def test_rm_says_so_when_opencode_is_missing(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        (self.root / "bin/opencode").unlink()
        out = self.dev("wt", "rm", "feat", env={"PATH": f"{self.root / 'bin'}:/usr/bin:/bin"})
        self.assertIn("opencode: could not archive part of a session: opencode is not installed", out)
        self.assertIn("opencode: could not archive part of a session: skipped: opencode is not installed", out)
        self.assertEqual([], list((self.home / ".local/share/dev-cli").glob(".db-*")))
        self.assertIn("claude --resume c1", out)

    def test_a_second_rm_puts_the_sessions_with_the_dev_the_first_archived(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / ".dev/notes/n.md").write_text("note")
        archive = self.home / ".local/share/dev-cli/archive/proj/feat"
        # As a dev wt rm stopped after moving .dev/ leaves it.
        first = archive / "20260101-000000"
        first.parent.mkdir(parents=True)
        shutil.move(str(wt / ".dev"), first)
        self.agent_sessions(wt)
        self.dev("wt", "rm", "feat")
        self.assertEqual([first], list(archive.iterdir()))
        self.assertIn("claude --resume c1", (first / "sessions/index.txt").read_text())
        self.dev("wt", "open", "feat")
        self.assertEqual("note", (wt / ".dev/notes/n.md").read_text())

    def test_a_restored_dev_gets_sessions_ignored(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / ".dev/.gitignore").write_text("outputs/\ntmp/\nshare/\n")
        self.dev("wt", "rm", "feat")
        self.dev("wt", "open", "feat")
        self.assertEqual("outputs/\ntmp/\nshare/\nsessions/\n", (wt / ".dev/.gitignore").read_text())

    def test_an_export_that_is_not_json_is_left_out_with_a_warning(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        (self.root / "bin/opencode").write_text("#!/bin/sh\nprintf '\\377\\376{}'\n")
        out = self.dev("wt", "rm", "feat")
        self.assertIn("opencode export --pure ses_o1 printed no JSON", out)
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        index = (archived / "sessions/index.txt").read_text()
        self.assertIn("claude --resume c1", index)
        self.assertNotIn("opencode -s", index)

    def test_rm_archives_a_conversation_database_it_cannot_read_as_it_is(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        db = self.home / ".gemini/antigravity-cli/conversations/a1.db"
        db.write_bytes(b"not a database")
        out = self.dev("wt", "rm", "feat")
        self.assertNotIn("could not archive", out)
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertEqual(b"not a database", (archived / "sessions/agy/a1.db").read_bytes())
        self.assertTrue((archived / "sessions/agy/a1.pbtxt").exists())

    def test_rm_archives_sessions_with_links_and_read_only_files_again(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        claude = self.agent_sessions(wt)
        grok = self.home / ".grok/sessions" / quote(str(wt), safe="") / "g1"
        (grok / "link").symlink_to("summary.json")
        (grok / "sublink").symlink_to("subagents")
        (claude / "c1.jsonl").chmod(0o444)
        (claude / "c1/subagents/agent-a.jsonl").chmod(0o444)
        self.dev("wt", "rm", "feat")
        self.dev("wt", "open", "feat")
        out = self.dev("wt", "rm", "feat")
        self.assertNotIn("could not archive", out)
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertEqual("summary.json", os.readlink(archived / "sessions/grok/g1/link"))
        self.assertEqual("subagents", os.readlink(archived / "sessions/grok/g1/sublink"))
        self.assertTrue((archived / "sessions/claude/c1.jsonl").is_file())

    def test_rm_archives_a_dev_that_is_a_file(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        shutil.rmtree(wt / ".dev")
        (wt / ".dev").write_text("mine")
        self.dev("wt", "rm", "feat")
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertEqual("mine", archived.read_text())

    def test_rm_keeps_a_dev_that_is_a_file_apart_from_the_sessions(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        shutil.rmtree(wt / ".dev")
        (wt / ".dev").write_text("mine")
        self.dev("wt", "rm", "feat")
        archive = self.home / ".local/share/dev-cli/archive/proj/feat"
        [file] = [p for p in archive.iterdir() if p.is_file()]
        self.assertEqual("mine", file.read_text())
        self.dev("wt", "open", "feat")
        self.assertIn("claude --resume c1", (wt / ".dev/sessions/index.txt").read_text())

    def test_rm_of_a_worktree_deleted_by_hand_keeps_its_sessions(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        shutil.rmtree(wt)
        self.dev("wt", "rm", "feat")
        self.assertEqual(1, len(self.entries()))
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertIn("claude --resume c1", (archived / "sessions/index.txt").read_text())

    def test_rm_drops_the_store_copies_a_killed_dev_rm_left(self):
        stale = self.home / ".local/share/dev-cli/.db-old"
        (stale / "opencode").mkdir(parents=True)
        os.utime(stale, (time.time() - 7200,) * 2)
        self.dev("wt", "open", "feat")
        self.agent_sessions(self.wt("feat"))
        self.dev("wt", "rm", "feat")
        self.assertFalse(stale.exists())

    def test_rm_refuses_what_changed_while_it_archived(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        # An edit made while opencode exports.
        (self.root / "bin/opencode").write_text(f'#!/bin/sh\necho edit > "{wt}/new.txt"\necho "{{}}"\n')
        (wt / ".dev/.gitignore").write_text("outputs/\ntmp/\nshare/\n")
        self.assertIn("uncommitted", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(wt.is_dir())
        self.assertTrue(self.has_session("proj/feat"))
        self.assertIn("sessions/", (wt / ".dev/.gitignore").read_text().splitlines())
        self.assertIn("claude --resume c1", (wt / ".dev/sessions/index.txt").read_text())

    def test_rm_drops_a_write_ahead_log_the_store_no_longer_has(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        db = self.home / ".gemini/antigravity-cli/conversations/a1.db"
        db.with_name("a1.db-wal").write_bytes(b"old log")
        self.dev("wt", "rm", "feat")
        self.dev("wt", "open", "feat")
        self.assertTrue((wt / ".dev/sessions/agy/a1.db-wal").exists())
        db.with_name("a1.db-wal").unlink()
        self.dev("wt", "rm", "feat")
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertTrue((archived / "sessions/agy/a1.db").exists())
        self.assertFalse((archived / "sessions/agy/a1.db-wal").exists())

    def test_rm_refuses_a_session_opened_while_it_archived(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.agent_sessions(wt)
        self.sh("tmux", "kill-session", "-t", "=d0 proj/feat")
        self.assertFalse(self.has_session("proj/feat"))
        # dev wt open feat, run elsewhere while opencode exports, opens the session with a command in it.
        (self.root / "bin/opencode").write_text(
            f'#!/bin/sh\ntmux new-session -d -s "d0 proj/feat" -c "{wt}" "sleep 60"\necho "{{}}"\n')
        self.assertIn("this runs there", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(wt.is_dir())

    def test_rm_keep_tmp(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/tmp/build").write_text("build")
        self.dev("wt", "rm", "feat", "--keep-tmp")
        [archived] = (self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()
        self.assertTrue((archived / "tmp/build").exists())


if __name__ == "__main__":
    unittest.main()
