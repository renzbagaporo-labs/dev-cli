"""dev's commands, src/cli/, on the repositories and tmux server of support.py."""

import fcntl
import hashlib
import os
import re
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from support import DEV, DevCase, LOCK, Terminal, real_server


class CliTests(DevCase):
    def test_tmux_reaches_only_the_tests_own_server(self):
        self.dev("wt", "open", "main")
        # The main checkout's own branch: its session, and no worktree.
        self.assertEqual(1, len(self.entries()))
        # A TMUX naming another server is ignored.
        leaked = {"TMUX": f"{self.root / 'elsewhere.sock'},1,0"}
        self.assertEqual("d0 proj", self.sh("tmux", "list-sessions", "-F", "#{session_name}", env=leaked).stdout.strip())
        self.assertEqual(str(self.root / "tmux.sock"),
                         self.sh("tmux", "display-message", "-p", "#{socket_path}", env=leaked).stdout.strip())

    # dev wt open <branch>

    def test_a_new_branch_gets_a_locked_worktree_with_dev_and_a_session(self):
        out = self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.assertIn("tmux attach -t '=d0 proj/feat'", out)
        self.assertEqual("feat", self.git("branch", "--show-current", where=wt).stdout.strip())
        self.assertEqual(self.git("rev-parse", "origin/main").stdout, self.git("rev-parse", "feat").stdout)
        # --no-track: origin's main is not the new branch's upstream.
        self.assertNotEqual(0, self.git("rev-parse", "feat@{upstream}", check=False).returncode)
        self.assertEqual(LOCK, self.entry(wt)["locked"])
        for name in ("notes", "resources", "outputs", "tmp"):
            self.assertTrue((wt / ".dev" / name).is_dir(), name)
        self.assertEqual("outputs/\ntmp/\nshare/\nsessions/\n", (wt / ".dev/.gitignore").read_text())
        self.assertEqual("", self.git("status", "--porcelain", where=wt).stdout)
        self.assertTrue(self.has_session("proj/feat"))

    def test_a_branch_on_two_remotes_tracks_origin(self):
        self.sh("git", "-C", "seed", "switch", "-q", "-c", "shared")
        self.commit("seed", "shared")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "shared")
        self.sh("git", "-C", "seed", "push", "-q", str(self.root / "upstream.git"), "shared")
        self.git("fetch", "-q", "--all")
        self.dev("wt", "open", "shared")
        self.assertEqual("origin/shared", self.git("rev-parse", "--abbrev-ref", "shared@{upstream}").stdout.strip())

    def test_a_branch_only_on_another_remote_is_fetched(self):
        self.sh("git", "-C", "seed", "switch", "-q", "-c", "only-upstream")
        self.commit("seed", "upstream")
        self.sh("git", "-C", "seed", "push", "-q", str(self.root / "upstream.git"), "only-upstream")
        self.assertIn("git push sends it to origin", self.dev("wt", "open", "only-upstream"))
        self.assertEqual("upstream/only-upstream",
                         self.git("rev-parse", "--abbrev-ref", "only-upstream@{upstream}").stdout.strip())
        # As in a fork, where it is upstream's: tracked there, pushed to origin.
        self.assertEqual("origin", self.git("config", "branch.only-upstream.pushRemote").stdout.strip())

    def test_a_new_branch_fetches_only_its_name_and_origins_default_branch(self):
        # Pushed after the clone: a newer main, an unrelated branch and tag.
        newer = self.commit("seed", "newer")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main:unrelated")
        self.sh("git", "-C", "seed", "tag", "unrelated-tag")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "unrelated-tag")
        self.dev("wt", "open", "fresh")
        # Started from origin's main as it is now, not as it was at the clone.
        self.assertEqual(newer, self.git("rev-parse", "fresh").stdout.strip())
        refs = self.git("for-each-ref", "--format=%(refname)").stdout.split()
        self.assertNotIn("refs/remotes/origin/unrelated", refs)
        self.assertNotIn("refs/tags/unrelated-tag", refs)

    def test_a_branch_known_only_on_a_remote_is_fetched_again_and_a_local_tag_is_not(self):
        self.sh("git", "-C", "seed", "switch", "-q", "-c", "moving")
        self.commit("seed", "c1")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "moving")
        self.git("fetch", "-q", "origin")
        # Pushed since, as from another machine: origin/moving here is behind.
        newer = self.commit("seed", "c2")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "moving")
        self.dev("wt", "open", "moving")
        self.assertEqual(newer, self.git("rev-parse", "HEAD", where=self.wt("moving")).stdout.strip())
        # A tag held here is never fetched over, whatever origin's of the name is.
        self.git("tag", "keep", "main")
        mine = self.git("rev-parse", "keep").stdout.strip()
        self.sh("git", "-C", "seed", "tag", "keep", "HEAD")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "keep")
        self.dev("wt", "open", "keep")
        self.assertEqual(mine, self.git("rev-parse", "keep").stdout.strip())

    def test_a_tag_only_on_a_remote_is_fetched(self):
        self.sh("git", "-C", "seed", "tag", "v9")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "v9")
        self.dev("wt", "open", "v9")
        self.assertIn("detached", self.entry(self.wt("v9")))
        self.assertFalse(self.branch_exists("v9"))

    def test_dev_again_reuses_the_worktree_but_not_for_another_branch(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "feat")
        self.assertEqual(2, len(self.entries()))
        self.git("switch", "-q", "-c", "other", where=self.wt("feat"))
        self.assertIn("other", self.dev("wt", "open", "feat", ok=False))
        # Two branches with the same slug are the same rule.
        self.dev("wt", "open", "feature/foo")
        self.assertIn("feature/foo", self.dev("wt", "open", "feature-foo", ok=False))

    def test_a_branch_renamed_in_its_worktree_is_found_by_its_new_name(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "close", "feat")
        self.git("branch", "-m", "feat", "renamed", where=self.wt("feat"))
        # Opened, closed and removed where it is, not made again in a folder of the new name.
        self.assertIn(f"{self.wt('feat')}: tmux attach", self.dev("wt", "open", "renamed"))
        self.assertEqual(2, len(self.entries()))
        self.assertTrue(self.has_session("proj/feat"))
        self.dev("wt", "close", "renamed")
        self.assertFalse(self.has_session("proj/feat"))
        self.dev("wt", "rm", "renamed")
        self.assertFalse(self.wt("feat").exists())
        self.assertEqual(1, len(self.entries()))

    def test_a_folders_name_opens_its_worktree_unless_a_branch_has_it(self):
        self.dev("wt", "open", "feat/pay")
        self.assertIn(f"{self.wt('feat_pay')}: tmux attach", self.dev("wt", "open", "feat_pay"))
        self.assertEqual((2, False), (len(self.entries()), self.branch_exists("feat_pay")))
        self.git("branch", "feat_pay")
        self.assertIn("has feat/pay checked out, not feat_pay; dev wt open feat/pay opens it", self.dev("wt", "open", "feat_pay", ok=False))
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/feat_pay"), "sleep 98", "Enter")
        self.wait_for(lambda: "sleep 98" in self.dev("wt", "ls", "-l"), "the program")
        # Every command that is named goes by the branch.
        here = {**self.inside_tmux(), "TMUX_PANE": self.pane_of("proj/feat_pay")}
        self.assertIn("dev wt close -f feat/pay ends it all, after which dev wt open feat/pay offers", self.dev("wt", "close", env=here, cwd=self.wt("feat_pay"), ok=False))

    def test_a_name_from_before_a_dev_rename_leads_to_the_one_of_now(self):
        self.dev("wt", "open", "feat/login")
        self.dev("wt", "rename", "feat/login", "feat/signin")
        is_now = "feat/login is feat/signin since a dev wt rename"
        self.assertIn("no worktree for feat/login, which is feat/signin since a dev wt rename; dev wt rm feat/signin removes that", self.dev("wt", "rm", "feat/login", ok=False))
        for old in ("feat/login", "feat_login", "proj/feat_login"):
            self.assertIn(f"no other agent fits '{old}': {old} is proj/feat_signin since a dev wt rename", self.dev("agent", "tell", old, "hi", ok=False))

        def asked(answer):
            terminal = Terminal(self, sys.executable, str(DEV), "wt", "open", "feat/login")
            self.wait_for(lambda: f"{is_now}. Open that? [Y/n]" in terminal.text(), "the question")
            terminal.type(answer)
            return terminal

        terminal = asked("\n")
        self.wait_for(lambda: self.client_session() == "proj/feat_signin", "the one of now")
        self.assertFalse(self.wt("feat_login").exists() or self.branch_exists("feat/login"))
        terminal.close()
        terminal = asked("n\n")
        self.wait_for(lambda: self.client_session() == "proj/feat_login", "another one")
        terminal.close()
        self.dev("wt", "open", "feat/login")  # Which has the name now.
        self.assertNotIn("since a dev wt rename", self.dev("wt", "rm", "feat/login"))
        self.assertIn(f"dev: {is_now}, and dev wt open feat/signin opens that; this is another one", self.dev("wt", "open", "feat/login"))
        self.assertTrue(self.wt("feat_login").exists())

    def test_rm_refuses_a_name_whose_identifier_is_another_branchs(self):
        self.dev("wt", "open", "feature/foo")
        (self.wt("feature_foo") / ".dev/notes/a.md").write_text("kept\n", encoding="utf-8")
        out = self.dev("wt", "rm", "feature-foo", ok=False)
        self.assertIn("has feature/foo checked out, not feature-foo", out)
        self.assertTrue(self.wt("feature_foo").is_dir())
        self.assertEqual("kept\n", (self.wt("feature_foo") / ".dev/notes/a.md").read_text(encoding="utf-8"))
        self.assertIn("feature/foo", self.git("branch", "--list", "feature/foo").stdout)

    def test_from_always_makes_a_new_branch(self):
        self.dev("wt", "open", "x", "--from", "main")
        self.assertEqual(self.git("rev-parse", "main").stdout, self.git("rev-parse", "x").stdout)
        self.assertIn("is there already", self.dev("wt", "open", "x", "--from", "main", ok=False))
        # Refused before anything: the worktree's session is not taken for one left without it.
        self.assertTrue(self.has_session("proj/x"))
        self.dev("wt", "open", "feat/y")
        self.assertIn("is there already, with feat/y", self.dev("wt", "open", "feat.y", "--from", "main", ok=False))
        self.assertTrue(self.has_session("proj/feat_y"))
        self.assertFalse(self.branch_exists("feat.y"))

    def without_origin_head(self):
        # git 2.47's fetch does not create origin/HEAD; 2.48 and later would recreate it.
        self.git("remote", "set-head", "origin", "-d")
        self.git("config", "remote.origin.followRemoteHEAD", "never")

    def test_a_missing_origin_head_is_set_from_origins_default_branch(self):
        # As after git remote rename origin upstream and git remote add origin <fork>.
        self.without_origin_head()
        newer = self.commit("seed", "newer")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main")
        self.assertIn("set origin/HEAD to origin/main", self.dev("wt", "open", "new"))
        self.assertEqual("refs/remotes/origin/main",
                         self.git("symbolic-ref", "refs/remotes/origin/HEAD").stdout.strip())
        self.assertEqual(newer, self.git("rev-parse", "new").stdout.strip())

    def test_an_origin_head_naming_a_branch_gone_is_set_again(self):
        # As after origin's default branch is renamed and git fetch --prune.
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/gone")
        self.dev("wt", "open", "new")
        self.assertEqual("refs/remotes/origin/main",
                         self.git("symbolic-ref", "refs/remotes/origin/HEAD").stdout.strip())
        self.assertEqual(self.git("rev-parse", "origin/main").stdout, self.git("rev-parse", "new").stdout)

    def test_an_origin_head_set_to_another_branch_is_kept(self):
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main:develop")
        self.git("fetch", "-q", "origin")
        self.git("remote", "set-head", "origin", "develop")
        # Its tracking ref gone, as after git branch -dr, while origin still has it.
        self.git("update-ref", "-d", "refs/remotes/origin/develop")
        out = self.dev("wt", "open", "new")
        self.assertNotIn("set origin/HEAD", out)
        self.assertEqual("refs/remotes/origin/develop",
                         self.git("symbolic-ref", "refs/remotes/origin/HEAD").stdout.strip())

    def test_no_origin_head_and_origin_unreachable_is_an_error_with_a_hint(self):
        self.without_origin_head()
        self.git("remote", "set-url", "origin", str(self.root / "missing.git"))
        out = self.dev("wt", "open", "new", ok=False)
        self.assertIn("origin cannot be reached; pass --from <ref>", out)
        self.assertIn("git remote set-head origin <branch> once origin/<branch> is fetched", out)

    def test_an_origin_naming_no_branch_leaves_the_main_checkouts_branch_as_the_base(self):
        self.without_origin_head()
        self.sh("git", "-C", str(self.root / "origin.git"), "symbolic-ref", "HEAD", "refs/heads/unborn")
        local = self.commit("proj", "local")
        self.assertIn("origin's HEAD names none of its branches, which git remote set-head origin <branch>, "
                      "once fetched, sets; new starts from main, the main checkout's branch", self.dev("wt", "open", "new"))
        self.assertEqual(local, self.git("rev-parse", "new").stdout.strip())

    def test_without_a_remote_named_origin_the_main_checkouts_branch_is_the_base(self):
        self.git("remote", "rename", "origin", "elsewhere")
        local = self.commit("proj", "local")
        self.assertIn("there is no remote named origin; new starts from main, the main checkout's branch",
                      self.dev("wt", "open", "new"))
        self.assertEqual(local, self.git("rev-parse", "new").stdout.strip())
        self.assertNotEqual(0, self.git("rev-parse", "--abbrev-ref", "new@{upstream}", check=False).returncode)

    def base_picker(self):
        """A stand-in for fzf: saves the lines to $FZF_SAW, prints $QUERY, then the first line with
        $PICK, exiting 1 when none has it, or 130, as fzf on Escape, for PICK=CANCEL."""
        fzf = self.root / "bin/fzf"
        fzf.write_text('#!/bin/sh\necho "$@" > "$FZF_SAW.args"\ncat > "$FZF_SAW"\nprintf \'%s\\n\' "$QUERY"\n'
                       '[ "$PICK" = CANCEL ] && exit 130\n'
                       'line=$(grep -F -- "$PICK" "$FZF_SAW" | head -n 1)\n[ -n "$line" ] || exit 1\n'
                       'printf \'%s\\n\' "$line"\n')
        fzf.chmod(0o755)
        self.saw = self.root / "fzf-saw"
        return lambda pick, query="": {"PICK": pick, "QUERY": query, "FZF_SAW": str(self.saw)}

    def upstream_with_a_default_branch(self):
        """upstream, the second remote, with main and upstream/HEAD; then a newer main there, not fetched."""
        self.sh("git", "-C", "seed", "push", "-q", str(self.root / "upstream.git"), "main")
        self.git("fetch", "-q", "upstream")
        self.git("remote", "set-head", "upstream", "-a")
        newer = self.commit("seed", "upstream-newer")
        self.sh("git", "-C", "seed", "push", "-q", str(self.root / "upstream.git"), "main")
        self.sh("git", "-C", "seed", "reset", "-q", "--hard", "HEAD~1")
        return newer

    def dev_base(self, branch):
        return self.git("config", "--get", f"branch.{branch}.devBase", check=False).stdout.strip()

    def test_the_base_picker_offers_the_default_first_then_each_remotes_default_branch(self):
        picker = self.base_picker()
        newer = self.upstream_with_a_default_branch()
        self.git("tag", "v1", "main")
        self.dev("wt", "open", "feat", env=picker("the default"), tty=True)
        lines = self.saw.read_text().splitlines()
        # Names searched only: a commit id typed matches no other line by its id.
        self.assertIn("--nth 1", Path(f"{self.saw}.args").read_text())
        self.assertTrue(lines[0].startswith("origin/main\tthe default\t"), lines)
        self.assertTrue(lines[1].startswith("upstream/main\tupstream's default branch\t"), lines)
        # The main checkout's main only tracks origin/main, so it is not offered apart; it, and every
        # other branch and tag, is there to search.
        self.assertNotIn("main\tthe main checkout's branch", "\n".join(lines))
        self.assertTrue(any(line.startswith("v1\t") for line in lines), lines)
        self.assertEqual(self.git("rev-parse", "origin/main").stdout, self.git("rev-parse", "feat").stdout)
        self.assertEqual("refs/remotes/origin/main", self.dev_base("feat"))
        # Picked from a remote, it is fetched first: upstream's main as it is now.
        self.assertIn("feat2 starts from upstream/main", self.dev("wt", "open", "feat2", env=picker("upstream's default"), tty=True))
        self.assertEqual(newer, self.git("rev-parse", "feat2").stdout.strip())
        self.assertEqual("refs/remotes/upstream/main", self.dev_base("feat2"))
        # Typed, matching no line: taken as a ref itself.
        first = self.git("rev-list", "--max-parents=0", "main").stdout.strip()
        self.dev("wt", "open", "feat3", env=picker("no such line", query=first), tty=True)
        self.assertEqual(first, self.git("rev-parse", "feat3").stdout.strip())
        # Cancelled: nothing made.
        self.assertIn("no base picked, so feat4 was not made", self.dev("wt", "open", "feat4", env=picker("CANCEL"), tty=True, ok=False))
        self.assertFalse(self.branch_exists("feat4"))
        self.assertFalse(self.wt("feat4").exists())

    def test_the_base_picker_needs_a_terminal_and_a_choice(self):
        picker = self.base_picker()
        # One base to offer: nothing to ask.
        self.dev("wt", "open", "solo", env=picker("the default"), tty=True)
        self.assertFalse(self.saw.exists())
        self.upstream_with_a_default_branch()
        # No terminal, as for an agent: the default, without asking.
        self.dev("wt", "open", "quiet", env=picker("upstream"))
        self.assertFalse(self.saw.exists())
        self.assertEqual("refs/remotes/origin/main", self.dev_base("quiet"))

    def test_from_a_remotes_branch_fetches_it_first_and_is_recorded(self):
        newer = self.upstream_with_a_default_branch()
        self.assertIn("x starts from upstream/main", self.dev("wt", "open", "x", "--from", "upstream/main"))
        self.assertEqual(newer, self.git("rev-parse", "x").stdout.strip())
        self.assertEqual("refs/remotes/upstream/main", self.dev_base("x"))

    def test_ls_and_rm_measure_a_branch_against_its_own_base(self):
        self.upstream_with_a_default_branch()
        self.dev("wt", "open", "on_upstream", "--from", "upstream/main")
        work = self.commit(self.wt("on_upstream"), "upstream-work")
        self.dev("wt", "open", "on_origin")
        self.commit(self.wt("on_origin"), "origin-work")
        # on-upstream lands on upstream's main, as a pull request merged there, which then moves on; origin's
        # main stays as it was.
        upstream = str(self.root / "upstream.git")
        self.git("push", "-q", "upstream", f"{work}:refs/heads/main", where=self.wt("on_upstream"))
        self.sh("git", "-C", "seed", "fetch", "-q", upstream, "main")
        self.sh("git", "-C", "seed", "checkout", "-q", "FETCH_HEAD")
        self.commit("seed", "after-the-merge")
        self.sh("git", "-C", "seed", "push", "-q", upstream, "HEAD:refs/heads/main")
        self.sh("git", "-C", "seed", "checkout", "-q", "main")
        self.git("fetch", "-q", "upstream")
        rows = self.ls()
        self.assertIn("merged", rows["proj/on_upstream"]["state"])
        self.assertNotIn("merged", rows["proj/on_origin"]["state"])
        self.assertIn("deleted branch on_upstream", self.dev("wt", "rm", "on_upstream"))
        self.assertIn("kept branch on_origin, which is not merged into origin/main", self.dev("wt", "rm", "on_origin"))
        # Merged on upstream after the last fetch: dev wt rm fetches upstream's main itself.
        self.dev("wt", "open", "later", "--from", "upstream/main")
        later = self.commit(self.wt("later"), "later-work")
        # Pushed by its path, not as upstream, so the push does not move upstream/main here as a fetch would.
        self.git("push", "-q", str(self.root / "upstream.git"), f"{later}:refs/heads/main", where=self.wt("later"))
        self.assertIn("deleted branch later", self.dev("wt", "rm", "later"))

    def test_a_base_that_is_no_branch_is_recorded_as_its_commit(self):
        first = self.git("rev-parse", "main~0").stdout.strip()
        self.assertNotIn("cannot fetch", self.dev("wt", "open", "rel", "--from", "origin/main~0"))
        self.assertEqual(first, self.dev_base("rel"))
        # From the detached main checkout's HEAD, which then moves on with the branch's work: that is
        # no merge into the base, the commit it started from, so dev wt rm keeps the branch.
        self.git("checkout", "-q", "--detach")
        self.dev("wt", "open", "dh", "--from", "HEAD")
        self.assertEqual(first, self.dev_base("dh"))
        self.commit(self.wt("dh"), "work")
        self.git("merge", "-q", "--ff-only", "dh")
        self.assertIn("kept branch dh", self.dev("wt", "rm", "dh"))

    def test_a_branch_named_like_its_base_commit_keeps_its_work(self):
        short = self.git("rev-parse", "--short=7", "main").stdout.strip()
        self.dev("wt", "open", short, "--from", short)
        self.assertEqual(self.git("rev-parse", "main").stdout.strip(), self.dev_base(short))
        # Its folder, a C identifier, starts with _ before a digit.
        self.commit(self.wt(f"_{short}" if short[0].isdigit() else short), "unique")
        self.assertIn(f"kept branch {short}", self.dev("wt", "rm", short))
        self.assertTrue(self.branch_exists(short))

    def test_a_default_branch_renamed_on_origin_is_followed_though_the_old_one_is_known(self):
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main:trunk")
        self.sh("git", "-C", str(self.root / "origin.git"), "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.sh("git", "-C", "seed", "push", "-q", "origin", ":main")
        # proj still has origin/main, which origin/HEAD names.
        self.assertIn("set origin/HEAD to origin/trunk", self.dev("wt", "open", "new"))
        self.assertEqual("refs/remotes/origin/trunk", self.dev_base("new"))

    def test_a_base_named_by_dev_base_that_is_gone_is_an_error(self):
        self.dev("repo", "init", "main")
        self.git("branch", "-m", "main", "trunk")
        self.assertIn("dev.base is refs/heads/main, which names no commit", self.dev("wt", "open", "new", ok=False))

    def test_a_branch_named_like_a_remotes_branch_is_told_apart_in_the_picker(self):
        picker = self.base_picker()
        self.upstream_with_a_default_branch()
        self.git("branch", "origin/main", "main~0")
        self.dev("wt", "open", "feat", env=picker("the default"), tty=True)
        lines = self.saw.read_text().splitlines()
        self.assertTrue(lines[0].startswith("remotes/origin/main\tthe default\t"), lines)
        self.assertTrue(any(line.startswith("heads/origin/main\t") for line in lines), lines)
        self.assertEqual("refs/remotes/origin/main", self.dev_base("feat"))

    def test_a_branch_from_an_annotated_tag_is_not_merged_before_its_first_commit(self):
        self.git("tag", "-a", "-m", "v1", "v1", "main")
        self.dev("wt", "open", "ann", "--from", "v1")
        self.assertEqual("refs/tags/v1", self.dev_base("ann"))
        self.assertNotIn("merged", self.ls()["proj/ann"]["state"])

    def test_init_records_the_default_base(self):
        # Without a ref: origin/HEAD's branch.
        self.assertIn("new branches start from origin/main", self.dev("repo", "init"))
        self.assertEqual("refs/remotes/origin/main", self.git("config", "dev.base").stdout.strip())
        newer = self.upstream_with_a_default_branch()
        self.dev("repo", "init", "upstream/main")
        self.assertEqual("refs/remotes/upstream/main", self.git("config", "dev.base").stdout.strip())
        # Again without a ref: what is recorded, unchanged.
        self.assertIn("new branches start from upstream/main", self.dev("repo", "init"))
        self.assertIn("new starts from upstream/main", self.dev("wt", "open", "new"))
        self.assertEqual(newer, self.git("rev-parse", "new").stdout.strip())
        self.assertIn("nosuch names no commit", self.dev("repo", "init", "nosuch", ok=False))

    def test_init_with_origin_unreachable_records_nothing(self):
        self.without_origin_head()
        self.git("remote", "set-url", "origin", str(self.root / "missing.git"))
        self.assertIn("origin cannot be reached", self.dev("repo", "init", ok=False))
        self.assertNotEqual(0, self.git("config", "dev.base", check=False).returncode)

    def test_init_in_a_bare_repository_or_a_git_folder_makes_none(self):
        self.sh("git", "init", "-q", "--bare", "b.git")
        for where in (self.root / "b.git", self.main / ".git"):
            self.assertIn("bare repository, or inside a repository's .git", self.dev("repo", "init", cwd=where, ok=False))
            self.assertFalse((where / ".git").exists())

    def test_init_outside_a_repository_makes_one(self):
        plain = self.root / "plain"
        plain.mkdir()
        self.assertIn(f"made a git repository in {plain}, on main", self.dev("repo", "init", cwd=plain))
        self.assertEqual("refs/heads/main", self.git("config", "dev.base", where=plain).stdout.strip())
        self.assertIn("feat starts with no commits, as main, dev.base, has none yet", self.dev("wt", "open", "feat", cwd=plain))
        self.assertIn("not in a git repository", self.dev("repo", "init", "main", cwd=self.root / "seed/..", ok=False))

    def test_rm_counts_untracked_files_whatever_status_shows(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / "work.txt").write_text("unsaved")
        self.git("config", "status.showUntrackedFiles", "no")
        out = self.dev("wt", "rm", "feat", ok=False)
        self.assertIn("uncommitted", out)
        self.assertIn("work.txt", out)
        self.assertTrue((self.wt("feat") / "work.txt").exists())

    def test_rm_by_a_folder_name_that_is_a_branch_of_its_own_is_refused(self):
        self.dev("wt", "open", "feature/foo")
        self.git("branch", "feature_foo")
        out = self.dev("wt", "rm", "feature_foo", ok=False)
        self.assertIn("has feature/foo checked out, not feature_foo; dev wt rm feature/foo", out)
        self.assertTrue(self.wt("feature_foo").is_dir())
        self.assertTrue(self.branch_exists("feature/foo"))

    def test_rm_after_a_switch_in_a_worktree_named_like_its_branch_says_to_switch_back(self):
        self.dev("wt", "open", "feat")
        self.git("switch", "-q", "-c", "other", where=self.wt("feat"))
        out = self.dev("wt", "rm", "feat", ok=False)
        self.assertIn(f"has other checked out, not feat; git -C {self.wt('feat')} switch feat first", out)
        self.git("switch", "-q", "feat", where=self.wt("feat"))
        self.dev("wt", "rm", "feat")
        self.assertFalse(self.wt("feat").exists())

    def test_rm_suggests_the_folder_of_a_worktree_on_another_branch(self):
        self.dev("wt", "open", "feat/x")
        self.git("switch", "-q", "-c", "other", where=self.wt("feat_x"))
        self.assertIn("not feat/x; dev wt rm feat_x", self.dev("wt", "rm", "feat/x", ok=False))
        self.dev("wt", "rm", "feat_x")
        self.assertFalse(self.wt("feat_x").exists())

    def test_rm_keeps_a_branch_whose_base_is_a_commit_only_it_has(self):
        self.git("switch", "-q", "-c", "lost")
        commit = self.commit("proj", "precious")
        self.git("switch", "-q", "main")
        self.git("branch", "-q", "-D", "lost")
        self.dev("wt", "open", "rescue", "--from", commit)
        self.assertIn("kept branch rescue, the only branch or tag with its commits", self.dev("wt", "rm", "rescue"))
        self.assertTrue(self.branch_exists("rescue"))

    def test_rm_counts_a_background_job_in_its_own_pane(self):
        self.dev("wt", "open", "feat")
        shell = self.type_in_new_window("proj/feat", "sleep 300 &")
        panes = self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/feat')}", "-F",
                        "#{pane_id} #{pane_pid}").stdout.splitlines()
        pane = next(line.split()[0] for line in panes if line.split()[1] == str(shell))
        out = self.dev("wt", "rm", "feat", env={**self.inside_tmux(), "TMUX_PANE": pane}, ok=False)
        self.assertIn("sleep 300", out)
        self.assertTrue(self.wt("feat").is_dir())

    def test_from_head_in_a_worktree_is_that_worktrees(self):
        self.dev("wt", "open", "a")
        work = self.commit(self.wt("a"), "on-a")
        self.dev("wt", "open", "b", "--from", "HEAD", cwd=self.wt("a"))
        self.assertEqual(work, self.git("rev-parse", "b").stdout.strip())
        self.assertEqual("refs/heads/a", self.dev_base("b"))

    def test_a_dev_that_is_a_repository_of_its_own_is_no_repository(self):
        self.dev("wt", "open", "feat")
        self.sh("git", "init", "-q", str(self.wt("feat") / ".dev"))
        self.assertIn(".dev here is a git repository of its own",
                      self.dev("wt", "ls", cwd=self.wt("feat") / ".dev", ok=False))
        for folder in (self.wt("feat"), self.wt("feat") / ".dev"):
            self.assertIn("/proj/feat/", self.dev("web", "url", cwd=folder, env=self.SSH))

    def test_name_fixes_a_name_another_checkout_holds_or_a_folder_name_that_is_none(self):
        self.dev("wt", "ls")
        copy = self.root / "copy/proj"
        shutil.copytree(self.main, copy, symlinks=True)
        self.assertIn("is also the name of", self.dev("wt", "ls", cwd=copy, ok=False))
        self.dev("repo", "name", "other", cwd=copy)
        self.assertEqual("other", self.git("config", "dev.name", where=copy).stdout.strip())
        self.dev("wt", "ls", cwd=copy)
        spaced = self.root / "space repo"
        self.sh("git", "clone", "-q", "origin.git", str(spaced))
        self.assertIn("folder name is", self.dev("wt", "ls", cwd=spaced, ok=False))
        self.dev("repo", "name", "spaced", cwd=spaced)
        self.dev("wt", "ls", cwd=spaced)

    def test_name_moves_the_archive_and_the_hook(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/notes/n.md").write_text("note")
        self.dev("wt", "rm", "feat")
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True)
        hook.write_text("#!/bin/sh\ntouch hooked\n")
        hook.chmod(0o755)
        self.dev("repo", "name", "renamed")
        self.dev("wt", "open", "feat")
        worktree = self.home / ".local/share/dev-cli/worktrees/renamed/feat"
        self.assertEqual("note", (worktree / ".dev/notes/n.md").read_text())
        self.assertTrue((worktree / "hooked").exists())

    def lock_file(self, name, main=None):
        """dev's lock file name: repo for the repository's, else the worktree folder name's."""
        common = os.path.realpath((main or self.main) / ".git")
        key = hashlib.sha1(common.encode()).hexdigest()[:12]
        lock = self.home / ".local/share/dev-cli/locks" / (f"repo-{key}" if name == "repo" else f"worktree-{key}-{name}")
        lock.parent.mkdir(parents=True, exist_ok=True)
        return lock.open("a")

    def started(self, *args, env=None):
        return subprocess.Popen([sys.executable, str(DEV), *args], cwd=self.main, env={**self.env, **(env or {})},
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def wait_for_its_wait(self, child):
        """Read the output of a started() dev up to where it says that it waits for another; the rest is left."""
        said = b""
        while b"waiting for another dev" not in said:
            ready, _, _ = select.select([child.stdout], [], [], 15)
            chunk = os.read(child.stdout.fileno(), 4096) if ready else b""
            self.assertTrue(chunk, f"dev did not wait for the lock; it said {said}")
            said += chunk

    def test_rm_waits_for_another_dev_in_the_repository_and_checks_again(self):
        self.dev("wt", "open", "feat")
        with self.lock_file("feat") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rm = self.started("wt", "rm", "feat")
            self.wait_for_its_wait(rm)
            with self.assertRaises(subprocess.TimeoutExpired, msg="dev wt rm went on while another dev held the repository"):
                rm.wait(timeout=1)
            # Meanwhile, as another dev would: work the waiting dev wt rm must see.
            (self.wt("feat") / "new.txt").write_text("made while dev wt rm waited")
        out = rm.communicate(timeout=60)[0]
        self.assertEqual(1, rm.returncode, out)
        self.assertIn("new.txt", out)
        self.assertTrue((self.wt("feat") / "new.txt").exists())

    def test_dev_branch_at_once_records_each_and_keys_none_twice(self):
        # Named first: a repository's first runs at once race to write dev.name, which is left unlocked.
        self.dev("repo", "name")
        procs = [subprocess.Popen([sys.executable, str(DEV), "wt", "open", f"p{n}"], cwd=self.main, env=self.env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                 for n in range(8)]
        for proc in procs:
            self.assertEqual(0, proc.wait(timeout=120), proc.stdout.read())
        for n in range(8):
            self.assertEqual("refs/remotes/origin/main", self.dev_base(f"p{n}"))
            self.assertTrue((self.wt(f"p{n}") / ".dev").is_dir())
        keys = [name[:2] for name in self.sessions()]
        self.assertEqual(len(keys), len(set(keys)), keys)

    def test_a_worktree_git_is_just_adding_holds_nothing_up(self):
        self.dev("wt", "open", "feat")
        half = self.half_made()
        self.assertIn("commondir", self.git("worktree", "list", check=False).stderr)
        done = threading.Timer(0.4, (half / "commondir").write_text, ["../..\n"])
        done.start()
        self.addCleanup(done.join)
        self.assertEqual("feat", self.ls()["proj/feat"]["branch"])
        # One that stays so is said, and is not taken for a repaired one.
        (half / "commondir").write_text("")
        said = self.dev("wt", "ls", ok=False)
        self.assertIn("commondir", said)
        self.assertNotIn("reconnected", said)

    def test_rm_says_where_the_archive_is_and_ends_the_session_when_git_fails_on_the_branch(self):
        self.dev("wt", "open", "feat")
        real = shutil.which("git")
        for what, left in (("worktree remove", True), ("branch -D", False)):
            git = self.root / "bin/git"
            git.write_text(f'#!/bin/sh\ncase "$*" in *"{what}"*) echo "git is out of order" >&2; exit 128;; esac\nexec {real} "$@"\n')
            git.chmod(0o755)
            said = self.dev("wt", "rm", "feat", ok=False)
            git.unlink()
            self.assertIn("git is out of order", said)
            self.assertIn(str(self.archives()[-1]), said)
            self.assertEqual((left, left), (self.wt("feat").exists(), self.has_session("proj/feat")))
            self.assertTrue(self.branch_exists("feat"))
            if left:
                self.dev("wt", "open", "feat")

    def test_name_in_a_copy_leaves_the_original_its_archive_hook_and_worktrees(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/notes/n.md").write_text("note")
        self.dev("wt", "open", "gone")
        self.dev("wt", "rm", "gone")
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True)
        hook.write_text("#!/bin/sh\n")
        hook.chmod(0o755)
        dotgit = (self.wt("feat") / ".git").read_text()
        copy = self.root / "copy/proj"
        shutil.copytree(self.main, copy, symlinks=True)
        # Completion, dev wt ls and dev repo name in the copy: the original's worktree still names the original.
        self.dev("__complete", "wt", "open", "", cwd=copy)
        self.assertEqual(dotgit, (self.wt("feat") / ".git").read_text())
        self.assertIn("belongs to", self.dev("wt", "rm", "feat", cwd=copy, ok=False))
        self.dev("repo", "name", "copied", cwd=copy)
        self.assertEqual(dotgit, (self.wt("feat") / ".git").read_text())
        self.assertTrue(self.archives("gone"))
        self.assertTrue(hook.exists())
        self.assertFalse((self.home / ".local/share/dev-cli/archive/copied").exists())
        self.assertEqual("proj", self.dev("repo", "name").splitlines()[0])

    def test_init_head_in_a_worktree_is_that_worktrees(self):
        self.dev("wt", "open", "feat")
        self.commit(self.wt("feat"), "on-feat")
        self.assertIn("new branches start from feat", self.dev("repo", "init", "HEAD", cwd=self.wt("feat")))
        self.assertEqual("refs/heads/feat", self.git("config", "dev.base").stdout.strip())

    def test_a_session_tmux_cannot_make_is_an_error(self):
        shim = self.root / "failbin"
        shim.mkdir()
        (shim / "tmux").write_text("#!/bin/sh\necho no server here >&2\nexit 1\n")
        (shim / "tmux").chmod(0o755)
        out = self.dev("wt", "open", "feat", env={"PATH": f"{shim}:{self.env['PATH']}"}, ok=False)
        self.assertIn("tmux could not make the session d0 proj/feat: no server here", out)
        self.assertNotIn("tmux attach", out)

    def test_rm_ends_the_session_also_when_git_fails_with_the_folder_gone(self):
        self.dev("wt", "open", "feat")
        git = self.root / "bin/git"
        git.write_text('#!/bin/sh\ncase "$*" in *"worktree remove"*) for last; do :; done; rm -rf "$last"; echo "git is out of order" >&2; exit 128;; '
                       f'esac\nexec {shutil.which("git")} "$@"\n')
        git.chmod(0o755)
        said = self.dev("wt", "rm", "feat", ok=False)
        git.unlink()
        for part in ("git is out of order", str(self.archives()[-1]), f"{self.wt('feat')} is gone"):
            self.assertIn(part, said)
        self.assertFalse(self.has_session("proj/feat"))
        self.assertTrue(self.branch_exists("feat"))
        self.dev("wt", "rm", "feat")  # What is left.
        self.assertFalse(self.branch_exists("feat"))

    def test_a_tracked_dev_link_to_nothing_is_left_with_a_word(self):
        (self.main / ".dev").symlink_to("../shared-dev")
        self.git("add", "-f", ".dev")
        self.git("commit", "-q", "-m", "link")
        out = self.dev("wt", "open", "lnk", "--from", "main")
        self.assertIn("which is not there; dev leaves it", out)
        self.assertTrue((self.wt("lnk") / ".dev").is_symlink())

    def test_a_branch_name_reaches_tmux_messages_as_text(self):
        # tmux logged by a shim in front of it, so what dev hands display-message is seen as sent.
        shim = self.root / "tmuxlog"
        shim.mkdir()
        log = self.root / "tmux.log"
        (shim / "tmux").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\nexec {shutil.which("tmux", path=self.env["PATH"])} "$@"\n')
        (shim / "tmux").chmod(0o755)
        logged = {"PATH": f"{shim}:{self.env['PATH']}"}
        branch = f"x#(id>{self.root}/pwn)"
        self.dev("wt", "open", "main")
        self.attach("proj")
        inside = {**self.inside_tmux(), **logged}
        self.dev("wt", "open", branch, env=inside)
        self.wait_for(lambda: self.client_session().startswith("proj/x"), "the switch")
        self.dev("wt", "rm", branch, env=inside)
        messages = [line for line in log.read_text().splitlines() if line.startswith("display-message -c")]
        self.assertTrue(messages, log.read_text())
        self.assertTrue(all("this terminal is on d0 proj now" in line for line in messages if "removed proj" in line), messages)
        time.sleep(1)
        self.assertFalse((self.root / "pwn").exists())

    def test_a_terminal_that_is_moved_says_from_what_and_where_to(self):
        if self.sh("tmux", "-V").stdout.startswith("tmux 3.2"):
            self.skipTest("display-message takes no client in tmux 3.2")
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        for args, says in ((("wt", "close", "-f", "feat"), r"closed session d\d proj/feat"), (("wt", "rm", "other"), "removed proj/other")):
            if args[1] == "close":
                self.attach("proj/feat")
            else:
                self.sh("tmux", "switch-client", "-c", self.sh("tmux", "list-clients", "-F", "#{client_name}").stdout.strip(), "-t", f"={self.full('proj/other')}")
            self.dev(*args)
            self.wait_for(lambda: self.client_session() == "proj", "the switch")
            self.assertRegex(self.sh("tmux", "show-messages").stdout, f"dev: {says}; this terminal is on d. proj now")

    def test_what_takes_over_a_second_is_said_on_a_terminal(self):
        self.dev("wt", "open", "feat")
        real = shutil.which("git")
        shim = self.root / "slow/git"
        shim.parent.mkdir()
        shim.write_text(f"""#!/bin/sh
case "$*" in *status*|*"worktree add"*) sleep 1.3;; esac
exec {real} "$@"
""")
        shim.chmod(0o755)
        slow = {"PATH": f"{shim.parent}:{os.environ['PATH']}"}
        path = f"env PATH={shlex.quote(slow['PATH'])}"
        for start, args, says in ((path, "wt ls", "dev: asking git about each worktree; this takes a while here"),
                                  (path, "wt open more --from main", "dev: making "),
                                  (path, "wt rm more", "dev: archiving what more has, and removing it; this takes a while"), ("", "wt ls", "")):
            terminal = Terminal(self, "/bin/sh", "-c", f"cd {self.main}; {start} {sys.executable} {DEV} {args} </dev/null; echo ended; sleep 60")
            self.wait_for(lambda: "ended" in terminal.text() or "[d" in terminal.text(), "it to end")
            (self.assertIn if says else self.assertNotIn)(says or "takes a while", terminal.text())
        self.assertNotIn("takes a while", self.dev("wt", "ls", env=slow))

    def test_close_without_a_branch_closes_the_session_dev_runs_in(self):
        self.dev("wt", "open", "feat1")
        self.dev("wt", "open", "feat2")
        self.attach("proj/feat2")
        env = {**self.inside_tmux(), "TMUX_PANE": self.pane_of("proj/feat1")}
        self.assertIn(f"closed session {self.full('proj/feat1')}", self.dev("wt", "close", cwd=self.wt("feat1"), env=env))
        self.assertTrue(self.has_session("proj/feat2"))
        self.assertEqual("proj/feat2", self.client_session())

    def test_dev_from_a_session_no_client_is_on_moves_no_client(self):
        self.dev("wt", "open", "feat1")
        self.dev("wt", "open", "feat2")
        self.attach("proj/feat2")
        env = {**self.inside_tmux(), "TMUX_PANE": self.pane_of("proj/feat1")}
        self.assertIn("tmux attach -t", self.dev("wt", "open", "feat3", cwd=self.wt("feat1"), env=env))
        time.sleep(0.5)
        self.assertEqual("proj/feat2", self.client_session())
        self.assertTrue(self.has_session("proj/feat3"))

    def test_a_hook_that_did_not_do_all_is_offered_again_and_never_run_twice_unasked(self):
        hook, ran = self.home / ".config/dev-cli/hooks/proj", self.root / "ran"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho x >>'{ran}'\n[ ! -e '{self.root}/wait' ] || exec sleep 60\n[ ! -e '{self.root}/bad' ] || exit 3\n")
        hook.chmod(0o755)
        times = lambda: len(ran.read_text().split())
        (self.root / "bad").touch()
        self.assertIn("exited 3; carrying on", self.dev("wt", "open", "one"))
        self.assertIn(f"{hook} exited 3 as this worktree was made; dev wt open one in a terminal asks whether to run it again", self.dev("wt", "open", "one"))
        self.assertEqual(1, times())

        def answer(name, says, typed):
            terminal = Terminal(self, "/bin/sh", "-c", f"stty -icrnl -isig -icanon -echo -opost; exec {sys.executable} {DEV} wt open {name}")  # As a killed tmux leaves it.
            self.wait_for(lambda: "Run it again? [y/N]" in terminal.text(), "the question")
            self.assertIn(says, terminal.text())
            terminal.type(typed)
            self.wait_for(lambda: self.client_session() == f"proj/{name}", "the session")
            terminal.close()

        answer("one", "exited 3 as this", "y\r")
        self.assertEqual(2, times())
        (self.root / "bad").unlink()
        answer("one", "exited 3 as this", "y\r")
        self.assertNotIn("in a terminal asks whether to run", self.dev("wt", "open", "one"))
        self.assertEqual(3, times())
        # One that was killed on the way, but not while it runs.
        (self.root / "wait").touch()
        runs = subprocess.Popen([sys.executable, str(DEV), "wt", "open", "two"], cwd=self.main, env=self.env, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for(lambda: times() == 4, "it to run")
        code = f"import sys; sys.path.insert(0, {str(DEV.parent)!r}); from cli.worktrees import hook_left; print(hook_left({str(self.main)!r}, {str(self.wt('two'))!r}))"
        self.assertEqual("\n", self.sh(sys.executable, "-c", code).stdout)
        os.killpg(runs.pid, signal.SIGKILL)
        runs.wait()
        answer("two", "was stopped on the way as this", "\r")
        self.assertNotIn("in a terminal asks whether to run", self.dev("wt", "open", "two"))
        self.assertEqual(4, times())

    def test_a_slow_hook_holds_up_no_other_worktree_and_a_hook_may_run_dev(self):
        self.dev("wt", "open", "other")
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True, exist_ok=True)
        started, go = self.root / "hook-started", self.root / "hook-go"
        # Runs until told to go on, or 30 s, should the test fail before it does.
        hook.write_text(f"#!/bin/sh\ntouch '{started}'\n"
                        f"for _ in $(seq 300); do [ -e '{go}' ] && exit; sleep 0.1; done\n")
        hook.chmod(0o755)
        slow = self.started("wt", "open", "feat")
        self.addCleanup(slow.communicate, timeout=60)
        self.addCleanup(go.touch)
        self.wait_for(started.exists, "the hook to start")
        self.dev("wt", "rm", "other")
        self.assertIsNone(slow.poll(), "the hook ended before dev wt rm other did")
        go.touch()
        slow.communicate(timeout=60)
        # A hook that runs dev itself, for another worktree.
        hook.write_text(f"#!/bin/sh\n[ \"$(basename $PWD)\" = outer ] && exec {sys.executable} {DEV} wt open inner\nexit 0\n")
        outer = self.started("wt", "open", "outer")
        self.assertEqual(0, outer.wait(timeout=60), outer.stdout.read())
        self.assertTrue(self.wt("inner").is_dir())

    def test_dev_branch_in_a_copy_leaves_the_originals_worktree(self):
        self.dev("wt", "open", "feat")
        copy = self.root / "copy/proj"
        shutil.copytree(self.main, copy, symlinks=True)
        self.dev("repo", "name", "copied", cwd=copy)
        shutil.rmtree(self.wt("feat") / ".dev")
        self.assertIn("belongs to", self.dev("wt", "open", "feat", cwd=copy, ok=False))
        self.assertFalse((self.wt("feat") / ".dev").exists())
        self.assertFalse(self.has_session("copied/feat"))

    def test_name_over_one_that_is_no_name_touches_no_file(self):
        precious = self.root / "precious"
        precious.write_text("keep")
        self.git("config", "dev.name", str(precious))
        self.dev("repo", "name", "fixed")
        self.assertEqual("keep", precious.read_text())
        self.assertEqual("fixed", self.git("config", "dev.name").stdout.strip())

    def test_rm_waiting_on_another_finds_the_worktree_gone_and_makes_nothing(self):
        self.dev("wt", "open", "feat")
        with self.lock_file("feat") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rm = self.started("wt", "rm", "feat")
            self.wait_for_its_wait(rm)
            # The other dev wt rm, finishing first.
            self.git("worktree", "remove", "-f", "-f", str(self.wt("feat")))
        out = rm.communicate(timeout=60)[0]
        self.assertEqual(1, rm.returncode, out)
        self.assertIn("removed meanwhile", out)
        self.assertFalse(self.wt("feat").exists())

    def test_close_by_a_name_of_the_same_folder_closes_no_other_branchs_session(self):
        self.dev("wt", "open", "feature/foo")
        self.git("branch", "feature-foo")
        self.assertIn("has feature/foo checked out, not feature-foo", self.dev("wt", "close", "feature-foo", ok=False))
        self.assertTrue(self.has_session("proj/feature_foo"))

    def test_name_printed_while_another_dev_holds_the_repository(self):
        self.dev("wt", "ls")
        with self.lock_file("repo") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            start = time.monotonic()
            self.assertEqual("proj", self.dev("repo", "name").splitlines()[0])
            self.assertLess(time.monotonic() - start, 5)

    def fresh(self, *commits):
        """A repository made with git init, with a commit for each message given and no remote."""
        path = self.root / "fresh"
        self.sh("git", "init", "-q", "-b", "main", str(path))
        for message in commits:
            self.commit(path, message)
        return path

    def fresh_wt(self, name):
        return self.home / ".local/share/dev-cli/worktrees/fresh" / name

    def test_a_repository_without_commits_starts_a_branch_without_any(self):
        fresh = self.fresh()
        self.assertIn("there is no remote named origin; feat starts with no commits, as main has none yet",
                      self.dev("wt", "open", "feat", cwd=fresh))
        listed = self.git("worktree", "list", "--porcelain", where=fresh).stdout
        self.assertIn("HEAD " + "0" * 40 + "\nbranch refs/heads/feat\nlocked", listed)
        self.assertTrue(self.has_session("fresh/feat"))
        # Opened again, not taken for a broken worktree.
        self.dev("wt", "open", "feat", cwd=fresh)
        self.assertIn("fresh/feat", self.ls(cwd=fresh))
        # The first commit, in the worktree, leaves the main checkout's branch without any.
        self.commit(self.fresh_wt("feat"), "first")
        self.assertNotEqual(0, self.git("rev-parse", "--verify", "--quiet", "HEAD", where=fresh, check=False).returncode)
        self.assertIn("fresh/feat", self.ls(cwd=fresh))
        out = self.dev("wt", "rm", "feat", cwd=fresh)
        self.assertIn("kept branch feat, which has nothing to be merged into", out)

    def test_rm_of_a_branch_without_commits(self):
        fresh = self.fresh()
        self.dev("wt", "open", "feat", cwd=fresh)
        (self.fresh_wt("feat") / "draft.txt").write_text("draft")
        self.assertIn("uncommitted changes", self.dev("wt", "rm", "feat", cwd=fresh, ok=False))
        (self.fresh_wt("feat") / "draft.txt").unlink()
        self.assertIn("no branch feat to delete, as it had no commits", self.dev("wt", "rm", "feat", cwd=fresh))
        self.assertFalse(self.fresh_wt("feat").exists())
        self.dev("wt", "open", "other", cwd=fresh)
        self.assertIn("no branch other to delete", self.dev("wt", "rm", "-D", "other", cwd=fresh))

    def test_without_a_remote_the_main_checkouts_branch_is_the_base_and_what_merges_into(self):
        fresh = self.fresh("first")
        self.assertIn("feat starts from main, the main checkout's branch", self.dev("wt", "open", "feat", cwd=fresh))
        self.assertEqual(self.git("rev-parse", "main", where=fresh).stdout,
                         self.git("rev-parse", "feat", where=fresh).stdout)
        self.commit(self.fresh_wt("feat"), "work")
        self.assertEqual("+1 -0", self.ls(cwd=fresh)["fresh/feat"]["state"])
        self.git("merge", "-q", "--no-ff", "--no-edit", "feat", where=fresh)
        self.assertIn("merged", self.ls(cwd=fresh)["fresh/feat"]["state"])
        self.assertIn("deleted branch feat", self.dev("wt", "rm", "feat", cwd=fresh))
        self.dev("wt", "open", "other", cwd=fresh)
        self.commit(self.fresh_wt("other"), "other")
        self.assertIn("kept branch other, which is not merged into main", self.dev("wt", "rm", "other", cwd=fresh))

    def test_a_detached_main_checkout_is_the_base_without_a_remote(self):
        fresh = self.fresh("first", "second")
        self.git("checkout", "-q", "--detach", "HEAD~1", where=fresh)
        head = self.git("rev-parse", "HEAD", where=fresh).stdout.strip()
        self.assertIn(f"feat starts from {head[:9]}, the main checkout's commit", self.dev("wt", "open", "feat", cwd=fresh))
        self.assertEqual(head, self.git("rev-parse", "feat", where=fresh).stdout.strip())
        self.commit(self.fresh_wt("feat"), "work")
        # Measured against the commit it started from, which it is not merged into.
        self.assertIn(f"kept branch feat, which is not merged into {head[:9]}", self.dev("wt", "rm", "feat", cwd=fresh))

    def test_a_tag_named_like_the_main_checkouts_branch(self):
        fresh = self.fresh("first")
        self.git("tag", "main", where=fresh)
        newer = self.commit(fresh, "second")
        self.dev("wt", "open", "feat", cwd=fresh)
        self.assertEqual(newer, self.git("rev-parse", "refs/heads/feat", where=fresh).stdout.strip())
        self.assertEqual("", self.ls(cwd=fresh)["fresh"]["state"])

    def test_a_plain_origin_head_is_the_base_while_origin_cannot_be_reached(self):
        self.git("update-ref", "--no-deref", "refs/remotes/origin/HEAD", "origin/main")
        self.git("config", "remote.origin.followRemoteHEAD", "never")
        self.git("remote", "set-url", "origin", str(self.root / "missing.git"))
        self.assertIn("starting from origin/HEAD as known locally", self.dev("wt", "open", "new"))
        self.assertEqual(self.git("rev-parse", "origin/main").stdout, self.git("rev-parse", "new").stdout)

    def test_an_empty_origin_then_the_first_push(self):
        self.sh("git", "init", "-q", "--bare", "empty.git")
        fresh = self.fresh("first")
        self.git("remote", "add", "origin", str(self.root / "empty.git"), where=fresh)
        self.assertIn("origin has no branches yet; feat starts from main", self.dev("wt", "open", "feat", cwd=fresh))
        self.git("push", "-q", "-u", "origin", "main", where=fresh)
        self.assertIn("set origin/HEAD to origin/main", self.dev("wt", "open", "feat2", cwd=fresh))

    def test_a_clone_of_an_empty_repository_starts_a_branch_without_commits(self):
        self.sh("git", "init", "-q", "--bare", "empty.git")
        self.sh("git", "clone", "-q", "empty.git", "fresh")
        self.assertIn("origin has no branches yet; feat starts with no commits",
                      self.dev("wt", "open", "feat", cwd=self.root / "fresh"))

    def test_ls_with_origin_head_and_a_main_checkout_without_commits(self):
        fresh = self.fresh()
        self.git("remote", "add", "origin", str(self.root / "origin.git"), where=fresh)
        self.assertIn("set origin/HEAD to origin/main", self.dev("wt", "open", "feat", cwd=fresh))
        rows = self.ls(cwd=fresh)
        self.assertEqual({"fresh", "fresh/feat"}, set(rows))
        self.assertEqual("", rows["fresh"]["state"])

    def test_a_broken_worktree_is_reported_not_opened(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        (self.main / ".git/worktrees/feat/HEAD").unlink()
        rows = self.ls()
        self.assertEqual("broken", rows["proj/feat"]["state"])
        self.assertIn("proj/other", rows)
        self.assertIn("broken worktree", self.dev("wt", "open", "feat", ok=False))

    def test_a_new_branch_without_the_network(self):
        self.git("remote", "set-url", "origin", str(self.root / "gone.git"))
        out = self.dev("wt", "open", "offline")
        self.assertIn("cannot reach origin", out)
        self.assertIn("cannot fetch origin's main", out)
        self.assertEqual(self.git("rev-parse", "origin/main").stdout, self.git("rev-parse", "offline").stdout)

    def test_a_worktree_folder_deleted_by_hand_is_made_again(self):
        self.dev("wt", "open", "feat")
        shutil.rmtree(self.wt("feat"))
        self.dev("wt", "open", "feat")
        self.assertEqual(LOCK, self.entry(self.wt("feat"))["locked"])
        self.assertTrue((self.wt("feat") / ".dev/notes").is_dir())

    def test_the_hook_no_submodules_and_a_submodule_cwd(self):
        self.add_submodule()
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True)
        hook.write_text('#!/bin/sh\necho "$DEV_MAIN $(pwd)" >> "$HOME/hook.log"\n')
        hook.chmod(0o755)
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        # Submodules are left for the user to fetch.
        self.assertFalse((wt / "libs/sub/c2.txt").exists())
        self.assertEqual(f"{self.main} {wt}\n", (self.home / "hook.log").read_text())
        self.git("submodule", "update", "--init", "--recursive", where=wt)
        self.assertIn("submodule", self.dev("wt", "ls", cwd=wt / "libs/sub", ok=False))

    def test_rm_checks_submodule_commits(self):
        self.add_submodule()
        # Pinned to a commit only a tag reaches, and clean: removed.
        self.dev("wt", "open", "clean")
        self.git("submodule", "update", "--init", "--recursive", where=self.wt("clean"))
        self.dev("wt", "rm", "clean")
        # A commit made inside the submodule and recorded in the branch: kept.
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        self.git("submodule", "update", "--init", "--recursive", where=wt)
        self.commit(wt / "libs/sub", "local")
        self.git("add", "libs/sub", where=wt)
        self.git("commit", "-q", "-m", "bump", where=wt)
        self.assertIn("libs/sub", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(wt.is_dir())

    def test_rm_refuses_a_worktree_inside_it(self):
        self.dev("wt", "open", "feat")
        nested = self.wt("feat") / ".dev/tmp/spike/worktree"
        self.git("worktree", "add", "-q", "-b", "spike", str(nested), where=self.wt("feat"))
        (nested / "work.txt").write_text("uncommitted")
        self.assertIn("inside", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue((nested / "work.txt").exists())
        # Removed first, as the refusal says: then dev wt rm goes on.
        (nested / "work.txt").unlink()
        self.git("worktree", "remove", str(nested), where=self.wt("feat"))
        self.dev("wt", "rm", "feat")
        self.assertFalse(self.wt("feat").exists())

    def test_rm_refuses_commits_on_a_detached_head(self):
        self.git("tag", "v1")
        self.dev("wt", "open", "v1")
        wt = self.wt("v1")
        self.assertIn("detached", self.entry(wt))
        # Found again by its path, as no branch names it.
        self.dev("wt", "open", "v1")
        self.assertEqual(2, len(self.entries()))
        self.commit(wt, "fix")
        self.assertIn("git checkout -b", self.dev("wt", "rm", "v1", ok=False))
        self.git("switch", "-q", "-c", "keep", where=wt)
        self.assertIn("kept branch keep", self.dev("wt", "rm", "v1"))
        self.assertTrue(self.branch_exists("keep"))

    def test_rm_keeps_an_unmerged_branch_unless_told(self):
        self.dev("wt", "open", "feat")
        self.commit(self.wt("feat"), "work")
        self.assertIn("git branch -D feat", self.dev("wt", "rm", "feat"))
        self.assertTrue(self.branch_exists("feat"))
        self.dev("wt", "open", "other")
        self.commit(self.wt("other"), "work")
        self.dev("wt", "rm", "-D", "other")
        self.assertFalse(self.branch_exists("other"))

    def test_rm_deletes_a_branch_merged_on_the_remote(self):
        self.dev("wt", "open", "feat")
        self.commit(self.wt("feat"), "work")
        self.git("push", "-q", "origin", "feat", where=self.wt("feat"))
        # Merged by someone else, so proj's origin/main is stale until dev wt rm fetches.
        self.sh("git", "-C", "seed", "fetch", "-q", "origin", "feat")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "FETCH_HEAD:main")
        self.assertIn("deleted branch feat", self.dev("wt", "rm", "feat"))

    def test_rm_and_dev_leave_worktrees_dev_did_not_make(self):
        self.git("worktree", "add", "-q", "-b", "manual", str(self.wt("manual")))
        self.assertIn("did not make", self.dev("wt", "rm", "manual", ok=False))
        self.assertIn("did not make", self.dev("wt", "open", "manual", ok=False))

    def test_rm_refuses_while_a_shell_script_runs(self):
        self.dev("wt", "open", "feat")
        # tmux names the script's interpreter, bash, as the pane's command. Kept
        # outside the worktree, which would otherwise have uncommitted changes.
        build = self.root / "build.sh"
        build.write_text("#!/bin/bash\nwhile [ ! -e done ]; do sleep 0.1; done\n")
        build.chmod(0o755)
        shell = self.type_in_new_window("proj/feat", "./build.sh", cwd=self.root)
        self.assertIn("is open still, and this runs there", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(self.wt("feat").is_dir())
        (self.root / "done").touch()
        self.wait_for(lambda: self.sh("pgrep", "-P", shell, check=False).returncode, "build.sh to end")
        self.dev("wt", "rm", "feat")
        self.assertFalse(self.wt("feat").exists())

    def test_a_symlinked_worktree_folder(self):
        real = self.root / "real"
        real.mkdir()
        (self.home / ".local/share/dev-cli").mkdir(parents=True, exist_ok=True)
        (self.home / ".local/share/dev-cli/worktrees").symlink_to(real)
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "feat")
        self.assertEqual(2, len(self.entries()))
        shutil.rmtree(real / "proj/feat")
        self.dev("wt", "rm", "feat")
        self.assertEqual(1, len(self.entries()))

    def test_the_folder_is_the_branch_as_a_c_identifier(self):
        self.dev("wt", "open", "feat/my-new.feat")
        wt = self.wt("feat_my_new_feat")
        self.assertEqual("refs/heads/feat/my-new.feat", self.entry(wt)["branch"])
        self.assertTrue(self.has_session("proj/feat_my_new_feat"))
        self.dev("wt", "open", "1.2-hotfix")
        self.assertTrue(self.wt("_1_2_hotfix").is_dir())
        # Found again by the same name.
        self.dev("wt", "open", "feat/my-new.feat")
        self.assertEqual(3, len(self.entries()))

    def test_worktrees_go_under_home_dev_named_by_dev_name(self):
        self.dev("wt", "open", "feat")
        feat = self.wt("feat")
        self.assertEqual(LOCK, self.entry(feat)["locked"])
        self.assertEqual("proj\n", self.git("config", "--local", "dev.name").stdout)
        # From a worktree too: found, made, listed and removed through git.
        self.dev("wt", "open", "other", cwd=feat)
        self.assertEqual(LOCK, self.entry(self.wt("other"))["locked"])
        self.dev("wt", "open", "feat", cwd=feat)
        self.assertEqual(3, len(self.entries()))
        self.assertIn("proj/other", self.dev("wt", "ls", cwd=feat))
        self.dev("wt", "rm", "other", cwd=feat)
        self.assertIsNone(self.entry(self.wt("other")))
        self.assertIn("no worktree for gone", self.dev("wt", "rm", "gone", cwd=feat, ok=False))

    def test_dev_name_outlives_moving_and_renaming_the_main_checkout(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/notes/n.md").write_text("note")
        moved = self.root / "elsewhere/proj-renamed"
        moved.parent.mkdir()
        self.main.rename(moved)
        # The worktree has lost its repository until the main checkout repairs it.
        self.assertIn("run dev once in the main checkout", self.dev("wt", "ls", cwd=self.wt("feat"), ok=False))
        self.main = moved
        self.assertIn("git worktree repair reconnected", self.dev("wt", "ls"))
        self.assertEqual("", self.git("status", "--porcelain", where=self.wt("feat")).stdout)
        # Same name after the rename: same folder, same session names.
        self.dev("wt", "open", "other")
        self.assertTrue(self.wt("other").is_dir())
        self.assertIn("proj/feat", self.ls())
        self.dev("wt", "rm", "feat")
        self.assertTrue(any((self.home / ".local/share/dev-cli/archive/proj/feat").iterdir()))

    def second_checkout(self, where="other/proj"):
        """Another clone with the main checkout's folder name, at where under the test root."""
        self.sh("git", "clone", "-q", "origin.git", where)
        return self.root / where

    def name_of(self, main):
        return self.git("config", "--local", "dev.name", where=main).stdout.strip()

    def holder(self, name):
        return (self.home / ".local/share/dev-cli/names" / name).read_text().strip()

    def test_a_second_checkout_of_the_same_name_takes_its_own_dev_name(self):
        second = self.second_checkout()
        self.git("config", "--local", "dev.name", "proj-2", where=second)
        self.dev("wt", "open", "feat", cwd=second)
        self.assertTrue((self.home / ".local/share/dev-cli/worktrees/proj-2/feat").is_dir())
        self.assertTrue(self.has_session("proj-2/feat"))
        self.assertEqual(str(second), self.holder("proj-2"))
        for bad in ("a/b", "a b", "a@", "a@b@c", "a+b", "a@.."):
            self.git("config", "--local", "dev.name", bad, where=second)
            self.assertIn("<name>@<folder>+<folder>", self.dev("wt", "open", "x", cwd=second, ok=False))

    def test_a_second_checkout_is_named_by_its_path_and_a_third_by_more_of_it(self):
        self.dev("wt", "open", "feat")
        self.assertEqual(str(self.main), self.holder("proj"))
        second = self.second_checkout()
        out = self.dev("wt", "open", "feat", cwd=second)
        self.assertIn("proj is the name of another checkout; this one is proj@other", out)
        self.assertEqual("proj@other", self.name_of(second))
        self.assertTrue((self.home / ".local/share/dev-cli/worktrees/proj@other/feat").is_dir())
        self.assertTrue(self.has_session("proj/feat"))
        self.assertTrue(self.has_session("proj@other/feat"))
        self.assertIn("proj@other/feat", self.dev("wt", "ls", cwd=second))
        # The first checkout's worktree and name are untouched.
        self.assertEqual("proj", self.name_of(self.main))
        self.assertEqual(2, len(self.entries()))
        # A third, whose nearest folder is also other, adds the next one; its archive follows.
        third = self.second_checkout("more/other/proj")
        self.assertIn("this one is proj@other+more", self.dev("wt", "open", "feat", cwd=third))
        self.assertTrue((self.home / ".local/share/dev-cli/worktrees/proj@other+more/feat").is_dir())
        self.dev("wt", "rm", "feat", cwd=third)
        self.assertTrue(any((self.home / ".local/share/dev-cli/archive/proj@other+more/feat").iterdir()))

    def test_a_name_is_held_without_worktrees_or_sessions(self):
        # The registry, not what happens to be open, says who holds a name.
        self.dev("wt", "open", "main")
        self.sh("tmux", "kill-server", check=False)
        second = self.second_checkout()
        self.assertIn("this one is proj@other", self.dev("wt", "open", "main", cwd=second))
        self.assertTrue(self.has_session("proj@other"))
        self.assertFalse(self.has_session("proj"))
        self.assertEqual("proj@other\n", self.dev("repo", "name", cwd=second))
        self.assertEqual("proj\n", self.dev("repo", "name"))

    def test_a_held_name_outlives_its_checkout_until_dev_name_takes_it(self):
        self.dev("wt", "open", "main")
        self.sh("tmux", "kill-server", check=False)
        shutil.rmtree(self.main)
        second = self.second_checkout()
        self.assertIn("this one is proj@other", self.dev("wt", "open", "main", cwd=second))
        self.assertIn("is now proj", self.dev("repo", "name", "proj", cwd=second))
        self.assertEqual(str(second), self.holder("proj"))
        self.assertFalse((self.home / ".local/share/dev-cli/names/proj@other").exists())

    def test_the_same_dev_name_set_by_hand_in_two_checkouts_is_refused(self):
        self.dev("wt", "open", "main")
        second = self.second_checkout()
        self.git("config", "--local", "dev.name", "proj", where=second)
        self.assertIn(f"dev.name proj is also the name of {self.main}", self.dev("wt", "open", "main", cwd=second, ok=False))

    def test_a_moved_checkout_keeps_its_name(self):
        self.dev("wt", "open", "main")
        self.sh("tmux", "kill-server", check=False)
        moved = self.root / "elsewhere/proj"
        moved.parent.mkdir()
        self.main.rename(moved)
        self.main = moved
        self.dev("wt", "open", "main")
        self.assertEqual(str(moved), self.holder("proj"))
        self.assertEqual("proj", self.name_of(moved))

    def test_name_sets_the_name_and_renames_the_main_session(self):
        self.dev("wt", "open", "main")
        self.assertIn("is now work", self.dev("repo", "name", "work"))
        self.assertEqual("work", self.name_of(self.main))
        self.assertEqual(str(self.main), self.holder("work"))
        self.assertFalse((self.home / ".local/share/dev-cli/names/proj").exists())
        self.assertTrue(self.has_session("work"))
        self.assertFalse(self.has_session("proj"))
        self.dev("wt", "open", "feat")
        self.assertTrue((self.home / ".local/share/dev-cli/worktrees/work/feat").is_dir())
        self.assertTrue(self.has_session("work/feat"))
        self.assertIn("<name>@<folder>+<folder>", self.dev("repo", "name", "a b", ok=False))
        # Refused while worktrees carry the current name, and for a name another checkout holds.
        self.assertIn("dev wt rm each first", self.dev("repo", "name", "other", ok=False))
        self.dev("wt", "rm", "feat")
        second = self.second_checkout()
        self.dev("wt", "open", "x", cwd=second)
        self.assertIn("proj is the name of another checkout", self.dev("repo", "name", "proj", ok=False))
        self.dev("repo", "name", "other")
        self.assertEqual("other\n", self.dev("repo", "name"))

    def test_sessions_get_the_first_key_no_session_starts_with(self):
        # tmux's own name for an unnamed session takes no key; these two do.
        for name in ("0", "d0", "d1x"):
            self.sh("tmux", "new-session", "-d", "-s", name)
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.assertEqual("d2 proj/feat", self.full("proj/feat"))
        self.assertEqual("d3 proj", self.full("proj"))
        # The same session again, and tmux -t <key> reaches it.
        self.dev("wt", "open", "feat")
        self.assertEqual(5, len(self.sessions()))
        self.assertEqual("d2 proj/feat", self.sh("tmux", "display-message", "-p", "-t", "d2",
                                                 "#{session_name}").stdout.strip())
        self.assertEqual("d2", self.ls()["proj/feat"]["key"])
        # A key freed by dev wt rm is given again; past d9 come the letters.
        self.dev("wt", "rm", "feat")
        self.dev("wt", "open", "other")
        self.assertEqual("d2 proj/other", self.full("proj/other"))
        for key in "456789":
            self.sh("tmux", "new-session", "-d", "-s", f"d{key}")
        self.dev("wt", "open", "late")
        self.assertEqual("da proj/late", self.full("proj/late"))

    def test_a_session_left_without_its_worktree_is_listed_and_ended(self):
        # As when the worktree goes outside dev, by git worktree remove or by hand.
        self.dev("wt", "open", "feat")
        self.dev("wt", "rm", "feat")
        self.sh("tmux", "new-session", "-d", "-s", "d4 proj/feat", "-c", str(self.root))
        row = self.ls()["proj/feat"]
        self.assertEqual(("d4", "", "no worktree"), (row["key"], row["branch"], row["state"]))
        # Busy, it stays; idle, dev wt rm ends it.
        self.type_in_new_window("proj/feat", "sleep 300")
        self.assertIn("sleep", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(self.has_session("proj/feat"))
        self.sh("tmux", "kill-session", "-t", "=d4 proj/feat")
        self.sh("tmux", "new-session", "-d", "-s", "d4 proj/feat", "-c", str(self.root))
        self.assertIn("ended session d4 proj/feat, whose worktree is gone", self.dev("wt", "rm", "feat"))
        self.assertFalse(self.has_session("proj/feat"))
        self.assertNotIn("proj/feat", self.ls())

    def test_a_busy_leftover_session_keeps_its_worktree_from_being_made_again(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "rm", "feat")
        self.sh("tmux", "new-session", "-d", "-s", "d4 proj/feat", "-c", str(self.root))
        shell = self.type_in_new_window("proj/feat", "sleep 300")
        refused = self.dev("wt", "open", "feat", ok=False)
        self.assertIn("d4 proj/feat, whose worktree is gone, is open still, and this runs there", refused)
        self.assertIn("dev wt close -f feat", refused)
        self.assertRegex(refused, r"\d+\.\d+  sleep 300")
        self.assertFalse(self.wt("feat").exists())
        self.assertEqual(1, len(self.entries()))
        self.assertTrue(self.has_session("proj/feat"))
        # Once what it runs has ended, dev wt open feat makes the worktree and replaces the session.
        for child in self.sh("pgrep", "-P", shell).stdout.split():
            os.kill(int(child), signal.SIGTERM)
        self.wait_for(lambda: self.sh("pgrep", "-P", shell, check=False).returncode, "sleep to end")
        self.dev("wt", "open", "feat")
        paths = dict(line.split("|", 1) for line in self.sh(
            "tmux", "list-sessions", "-F", "#{session_name}|#{session_path}").stdout.splitlines())
        self.assertEqual({"d0 proj/feat"}, set(paths))
        self.assertEqual(os.path.realpath(self.wt("feat")), os.path.realpath(paths["d0 proj/feat"]))

    def test_ls_lists_this_repos_worktrees(self):
        self.dev("wt", "open", "feat")
        self.commit(self.wt("feat"), "work")
        self.git("worktree", "add", "-q", "-b", "manual", str(self.root / "manual"))
        for cwd in (self.main, self.wt("feat")):
            with self.subTest(cwd=cwd):
                rows = self.ls(cwd=cwd)
                self.assertEqual({"key": "", "worktree": "proj", "branch": "main", "age": rows["proj"]["age"],
                                  "state": ""}, rows["proj"])
                feat = rows["proj/feat"]
                self.assertEqual(("d0", "feat", "+1 -0"), (feat["key"], feat["branch"], feat["state"]))
                self.assertRegex(feat["age"], r"^\d+(m|h|d|w|mo|y)$")
                self.assertEqual("not managed by dev", rows["proj/manual"]["state"])

    def test_ls_l_gives_each_worktree_its_size_and_that_of_its_dev(self):
        self.dev("wt", "open", "feat")
        (self.wt("feat") / ".dev/tmp").mkdir(parents=True, exist_ok=True)
        (self.wt("feat") / ".dev/tmp/build.bin").write_bytes(os.urandom(3 << 20))
        (self.main / "big.bin").write_bytes(os.urandom(2 << 20))
        rows = self.ls("-l")
        self.assertRegex(rows["proj/feat"]["size"], r"^3\.\dM$")
        self.assertRegex(rows["proj/feat"][".dev"], r"^3\.\dM$")
        # The main checkout leaves out .git, whose objects its worktrees share.
        self.assertRegex(rows["proj"]["size"], r"^2\.\dM$")
        self.assertRegex(rows["proj"][".dev"], r"^\d+K$")
        self.assertNotIn("SIZE", self.dev("wt", "ls"))

    def test_ls_names_what_runs_and_l_lists_each_pane(self):
        self.dev("wt", "open", "feat")
        for command in ("sleep 301", "cat", "tail -f /dev/null"):
            self.type_in_new_window("proj/feat", command)
        state = self.ls()["proj/feat"]["state"]
        self.assertRegex(state, r"^busy: (sleep|cat|tail), (sleep|cat|tail) \+1$")
        long = self.dev("wt", "ls", "-l")
        section = long.split("\n\n", 1)[1]
        self.assertEqual(self.full("proj/feat"), section.splitlines()[0])
        # window.pane, counted as the tmux in use counts them.
        self.assertRegex(section, r"\n  \d+\.\d+  sleep 301\n")
        self.assertRegex(section, r"\n  \d+\.\d+  cat\n")
        self.assertRegex(section, r"\n  \d+\.\d+  tail -f /dev/null")
        # Without -l, no section; dev wt rm names the same panes.
        self.assertNotIn("\n\n", self.dev("wt", "ls"))
        refused = self.dev("wt", "rm", "feat", ok=False)
        self.assertIn("each after its window.pane", refused)
        self.assertRegex(refused, r"\d+\.\d+  sleep 301")
        self.assertTrue(self.wt("feat").is_dir())

    def test_ls_marks_merged_busy_and_unfetched_submodules(self):
        self.add_submodule()
        self.git("pull", "-q")
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        # New, at origin/HEAD: not merged, as it has nothing of its own.
        self.assertEqual("no submodules", self.ls()["proj/feat"]["state"])
        self.git("submodule", "update", "--init", where=wt)
        self.commit(wt, "work")
        self.assertEqual("+1 -0", self.ls()["proj/feat"]["state"])
        # Merged into origin's main, which then moved on.
        self.git("push", "-q", "origin", "feat:main", where=wt)
        self.sh("git", "-C", "seed", "pull", "-q")
        self.commit("seed", "after")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.assertEqual("+0 -1 merged", self.ls()["proj/feat"]["state"])
        self.type_in_new_window("proj/feat", "sleep 300")
        self.assertEqual("+0 -1 merged busy: sleep", self.ls()["proj/feat"]["state"])

    def test_the_picker_marks_the_session_dev_runs_in_and_the_open_ones(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.dev("wt", "open", "other")
        self.dev("wt", "close", "other")
        picker = self.base_picker()
        inside = {**self.inside_tmux(), "TMUX_PANE": self.pane_of("proj/feat")}
        self.dev(cwd=self.wt("feat"), env={**picker("proj/other"), **inside}, tty=True)
        self.assertEqual({"○ proj", "● proj/feat", "  proj/other"},
                         {line.split("\t")[0] for line in self.saw.read_text().splitlines()})
        self.assertIn("--header ● current: proj/feat", Path(f"{self.saw}.args").read_text())
        # The mark is not part of what was picked.
        self.assertTrue(self.has_session("proj/other"))
        # Outside tmux: the open ones marked, no header.
        self.dev(cwd=self.main, env=picker("proj/other"), tty=True)
        self.assertEqual({"○ proj", "○ proj/feat", "○ proj/other"},
                         {line.split("\t")[0] for line in self.saw.read_text().splitlines()})
        self.assertNotIn("--header", Path(f"{self.saw}.args").read_text())
        # Outside a repository it marks the same way.
        self.dev(cwd=self.root, env={**picker("proj/other"), **inside}, tty=True)
        self.assertIn("● proj/feat\t", self.saw.read_text())
        self.assertIn("--header ● current: proj/feat", Path(f"{self.saw}.args").read_text())

    def test_outside_a_repo_dev_works_on_open_sessions_only(self):
        for args in (("repo", "name", "x"), ("wt", "open", "feat", "--from", "main")):
            with self.subTest(args=args):
                self.assertIn("not in a git repository", self.dev(*args, cwd=self.root, ok=False))
        self.assertIn("no open session or worktree feat", self.dev("wt", "open", "feat", cwd=self.root, ok=False))
        self.assertIn("no open session feat of a worktree dev made", self.dev("wt", "rm", "feat", cwd=self.root, ok=False))
        self.assertEqual("KEY  SESSION  PATH  STATE", self.dev("wt", "ls", cwd=self.root).strip())
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        rows = {line.split()[1]: line.split() for line in self.dev("wt", "ls", cwd=self.root).splitlines()[1:]}
        self.assertEqual([self.full("proj")[:2], "proj", str(self.main)], rows["proj"])
        self.assertEqual([self.full("proj/feat")[:2], "proj/feat", str(self.wt("feat"))], rows["proj/feat"])
        self.assertIn(f"tmux attach -t '={self.full('proj/feat')}'", self.dev("wt", "open", "proj/feat", cwd=self.root))
        self.assertIn(f"tmux attach -t '={self.full('proj')}'", self.dev("wt", "open", "proj", cwd=self.root))
        self.type_in_new_window("proj/feat", "sleep 300")
        out = self.dev("wt", "ls", "-l", cwd=self.root)
        self.assertIn("busy: sleep", out)
        self.assertIn("sleep 300", out)
        # The picker offers the sessions.
        self.assertIn(f"'={self.full('proj/feat')}'",
                      self.dev(cwd=self.root, env=self.base_picker()("proj/feat"), tty=True))

    def test_ls_a_lists_every_named_repository(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        second = self.second_checkout()
        self.dev("wt", "open", "x", cwd=second)
        self.dev("wt", "close", "feat")
        self.dev("wt", "close", "proj@other/x", cwd=self.root)
        self.sh("tmux", "new-session", "-d", "-s", "d7 else/y", "-c", str(self.root))
        # -a anywhere: every named repository's worktrees, closed ones too, this repository first.
        for cwd, first in ((self.root, "proj"), (second, "proj@other")):
            with self.subTest(cwd=str(cwd)):
                rows = self.ls("-a", cwd=cwd)
                self.assertEqual({"proj", "proj/feat", "proj@other", "proj@other/x", "else/y"}, set(rows))
                self.assertEqual(("", "feat"), (rows["proj/feat"]["key"], rows["proj/feat"]["branch"]))
                self.assertEqual("not registered", rows["else/y"]["state"])
                self.assertEqual(first, next(iter(rows)))
        # Without -a, this repository only.
        self.assertEqual({"proj", "proj/feat"}, set(self.ls()))
        # -la combines.
        self.type_in_new_window("proj", "sleep 300")
        self.assertIn("sleep 300", self.dev("wt", "ls", "-la", cwd=self.root))
        self.dev("wt", "open", "proj@other/x", cwd=self.root)
        # dev wt open <repo>/<name> outside a repository opens a closed worktree of a named repository.
        self.assertFalse(self.has_session("proj/feat"))
        self.assertIn(f"{self.wt('feat')}: tmux attach", self.dev("wt", "open", "proj/feat", cwd=self.root))
        self.assertTrue(self.has_session("proj/feat"))
        self.assertIn("no open session or worktree proj/nope", self.dev("wt", "open", "proj/nope", cwd=self.root, ok=False))
        # A named checkout that is gone is skipped with a note, only under -a.
        shutil.rmtree(second)
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj@other/x')}")
        out = self.dev("wt", "ls", "-a", cwd=self.root)
        self.assertIn(f"proj@other is held by {second}, which is gone", out)
        self.assertNotIn("proj@other/x", out)
        self.assertNotIn("is gone", self.dev("wt", "ls", cwd=self.root))

    def test_close_ends_the_session_and_keeps_the_worktree(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.assertIn("closed session", self.dev("wt", "close", "feat"))
        self.assertFalse(self.has_session("proj/feat"))
        self.assertTrue(self.wt("feat").is_dir())
        self.assertEqual(LOCK, self.entry(self.wt("feat"))["locked"])
        self.assertIn("no open session for feat", self.dev("wt", "close", "feat", ok=False))
        self.dev("wt", "open", "feat")
        self.assertTrue(self.has_session("proj/feat"))
        self.dev("wt", "close", "main")
        self.assertFalse(self.has_session("proj"))
        # Busy: refused, unless forced.
        self.type_in_new_window("proj/feat", "sleep 300")
        out = self.dev("wt", "close", "feat", ok=False)
        self.assertIn("sleep", out)
        self.assertIn("dev wt close -f", out)
        self.assertTrue(self.has_session("proj/feat"))
        self.dev("wt", "close", "-f", "feat")
        self.assertFalse(self.has_session("proj/feat"))
        # Outside the repository, by session name.
        self.dev("wt", "open", "feat")
        self.assertIn("no open session for proj/nope", self.dev("wt", "close", "proj/nope", cwd=self.root, ok=False))
        self.dev("wt", "close", "proj/feat", cwd=self.root)
        self.assertFalse(self.has_session("proj/feat"))
        self.assertIn("not in a session dev made", self.dev("wt", "close", ok=False))
        # Not in a session, with a terminal: the picker, this repository's sessions in one.
        picker = self.base_picker()
        self.dev("wt", "open", "feat")
        second = self.second_checkout()
        self.dev("wt", "open", "main", cwd=second)
        self.dev("wt", "close", env=picker("proj/feat"), tty=True)
        self.assertFalse(self.has_session("proj/feat"))
        self.assertNotIn("proj@other", self.saw.read_text())
        self.dev("wt", "close", cwd=self.root, env=picker("proj@other"), tty=True)
        self.assertFalse(self.has_session("proj@other"))
        self.assertIn("proj\t", self.saw.read_text())

    def test_rm_outside_a_repo_goes_through_the_open_session(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        second = self.second_checkout()
        self.dev("wt", "open", "x", cwd=second)
        self.assertIn("no open session proj/nope of a worktree dev made", self.dev("wt", "rm", "proj/nope", cwd=self.root, ok=False))
        self.assertIn("no open session proj of a worktree dev made", self.dev("wt", "rm", "proj", cwd=self.root, ok=False))
        (self.wt("feat") / "dirty.txt").write_text("x")
        self.assertIn("uncommitted changes", self.dev("wt", "rm", "proj/feat", cwd=self.root, ok=False))
        (self.wt("feat") / "dirty.txt").unlink()
        out = self.dev("wt", "rm", "proj/feat", cwd=self.root)
        self.assertIn(f"removed {self.wt('feat')}", out)
        self.assertIsNone(self.entry(self.wt("feat")))
        self.assertFalse(self.has_session("proj/feat"))
        # The picker offers only sessions of worktrees dev made: not the main checkouts.
        self.dev("wt", "rm", cwd=self.root, env=self.base_picker()("proj@other/x"), tty=True)
        self.assertEqual(["proj@other/x"], [line.split("\t")[0] for line in self.saw.read_text().splitlines()])
        self.assertFalse((self.home / ".local/share/dev-cli/worktrees/proj@other/x").exists())
        self.assertEqual(1, len(self.entries()))

    def test_login_keeps_a_hash_and_the_same_password_changes_nothing(self):
        self.assertIn(f"anyone who can reach port {self.port} of this machine gets a terminal as you", self.dev("web", "password", "--off"))
        self.assertIn("password set", self.login("correct horse\n"))
        file = self.home / ".config/dev-cli/password"
        kept = file.read_text()
        self.assertEqual(0o600, file.stat().st_mode & 0o777)
        self.assertNotIn("correct", kept)
        self.assertIn("that is the password already", self.login("correct horse"))
        self.assertEqual(kept, file.read_text())
        self.assertIn("at least 8 characters", self.dev("web", "password", ok=False))  # Nothing on standard input.
        self.assertEqual(kept, file.read_text())
        self.assertIn("password set", self.login("another one"))
        self.assertNotEqual(kept, file.read_text())
        self.assertEqual([file.name], [path.name for path in file.parent.iterdir() if "password" in path.name])
        self.assertIn("open without a password", self.dev("web", "password", "--off"))
        self.assertEqual(("off\n", 0o600), (file.read_text(), file.stat().st_mode & 0o777))

    def complete(self, *words, cwd=None):
        return self.dev("__complete", *words, cwd=cwd).split()

    def test_a_branch_with_a_command_in_its_name_is_completed_quoted(self):
        for name in ("x$(touch${IFS}ran)", "x;y", "x@y/z"):
            self.git("branch", name)
        (self.root / "bin/dev").symlink_to(DEV)
        script = (f'source {DEV.parent}/install/completion.bash; COMP_LINE="dev wt open x"; COMP_POINT=13; COMP_WORDS=(dev wt open x); COMP_CWORD=3; _dev; '
                  'printf "%s\\n" "${COMPREPLY[@]}"; for one in "${COMPREPLY[@]}"; do eval "echo $one"; done')
        said = self.sh("bash", "-c", script, cwd=self.main).stdout.splitlines()
        self.assertEqual(6, len(said), said)
        self.assertEqual({"x$(touch${IFS}ran)", "x;y", "x@y/z"}, {*said[3:]})
        self.assertIn("x@y/z", said[:3])
        self.assertFalse((self.main / "ran").exists())

    def test_tab_on_a_branch_with_a_command_in_its_name_runs_nothing(self):
        self.git("branch", name := "z;touch${IFS}ran")
        (self.root / "bin/dev").symlink_to(DEV)
        self.sh("tmux", "new-session", "-d", "-s", "typed", "-c", str(self.main), "env", f"PATH={self.env['PATH']}", "bash", "--norc", "--noprofile")
        says = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", "typed").stdout
        # With echo in the place of dev, which would open it.
        self.sh("tmux", "send-keys", "-t", "typed", f"source {DEV.parent}/install/completion.bash; complete -F _dev echo; echo re''ady", "Enter")
        self.wait_for(lambda: "\nready" in says(), "bash")
        self.sh("tmux", "send-keys", "-t", "typed", "echo wt open z", "Tab")
        self.wait_for(lambda: "IFS" in says(), "the completion")
        self.sh("tmux", "send-keys", "-t", "typed", "Enter")
        self.wait_for(lambda: f"\nwt open {name}" in says(), "echo to have the name")
        self.assertFalse((self.main / "ran").exists())

    def test_rm_refuses_while_git_is_in_the_middle_of_something(self):
        self.dev("wt", "open", "feat")
        for where, text in ((self.wt("feat"), "a"), (self.main, "b")):
            (where / "both").write_text(text)
            self.commit(where, f"both, {text}")
        self.sh("git", "-C", str(self.wt("feat")), "rebase", "-x", "false", "HEAD~1", check=False)
        self.assertEqual("", self.sh("git", "-C", str(self.wt("feat")), "status", "--porcelain").stdout)
        self.assertIn("a git rebase is under way", self.dev("wt", "rm", "feat", ok=False))
        self.assertTrue(self.wt("feat").exists())

    def test_completion(self):
        self.git("branch", "local-only")
        self.sh("git", "-C", "seed", "checkout", "-q", "-b", "remote-only")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "remote-only")
        self.git("fetch", "-q", "origin")
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        # The groups, then a group's commands, then what the command takes.
        self.assertEqual(["agent", "repo", "update", "web", "wt"], self.complete(""))
        self.assertEqual(["update"], self.complete("up"))
        self.assertEqual(["--help", "--version", "-a"], self.complete("-"))
        self.assertEqual(["close", "ls", "open", "rename", "rm"], self.complete("wt", ""))
        self.assertEqual(["base", "init", "name"], self.complete("repo", ""))
        self.assertEqual(["ls", "mcp", "start", "tell"], self.complete("agent", ""))
        self.assertEqual(["devices", "password", "share", "url"], self.complete("web", ""))
        # Nothing after a first word that is no group, nor after a command that is none.
        for words in (("fea",), ("feat", ""), ("ls", ""), ("rm", ""), ("--from", ""), ("--", ""), ("wt", "feat", ""), ("-a", "")):
            for cwd in (self.main, self.root):
                with self.subTest(words=words, cwd=cwd):
                    self.assertEqual([], self.complete(*words, cwd=cwd))
        # open: local branches, remote-only ones once nothing local matches, and refs after --from.
        self.assertEqual(["feat", "local-only", "main"], self.complete("wt", "open", ""))
        self.assertEqual(["remote-only"], self.complete("wt", "open", "rem"))
        self.assertEqual(["--from"], self.complete("wt", "open", "-"))
        self.assertEqual([], self.complete("wt", "open", "feat", ""))
        self.assertIn("origin/main", self.complete("wt", "open", "--from", ""))
        self.assertEqual(["feat", "local-only", "main"], self.complete("wt", "open", "--from", "main", ""))
        self.assertEqual(["feat", "local-only", "main"], self.complete("wt", "open", "--", ""))
        # rm: worktrees dev made; close: branches whose session is open; flags after a dash.
        self.assertEqual(["feat"], self.complete("wt", "rm", ""))
        self.assertEqual({"-D", "--keep-tmp"}, set(self.complete("wt", "rm", "-")))
        self.assertEqual((["feat"], [], ["--yes"]), (self.complete("wt", "rename", ""), self.complete("wt", "rename", "feat", ""),
                                                     self.complete("wt", "rename", "-")))
        self.assertEqual(["feat", "main"], self.complete("wt", "close", ""))
        self.dev("wt", "close", "feat")
        self.assertEqual(["main"], self.complete("wt", "close", ""))
        self.assertEqual(["-f"], self.complete("wt", "close", "-"))
        self.assertEqual({"-a", "-l"}, set(self.complete("wt", "ls", "-")))
        self.assertEqual([], self.complete("repo", "name", ""))
        for command in ("init", "base"):
            self.assertIn("origin/main", self.complete("repo", command, ""))
            self.assertEqual([], self.complete("repo", command, "main", ""))
        # share: its flags; no refs after its --from, and its file left to bash.
        self.assertEqual({"-m", "--from", "--session", "--curl"}, set(self.complete("web", "share", "-")))
        self.assertEqual([], self.complete("web", "share", "--from", ""))
        self.assertEqual([], self.complete("web", "share", ""))
        self.assertEqual(["--off"], self.complete("web", "password", "-"))
        self.assertEqual((["forget"], []), (self.complete("web", "devices", ""), self.complete("web", "devices", "forget", "")))
        # start: a branch, then its flags with their values.
        self.assertEqual((["feat", "local-only", "main"], []), (self.complete("agent", "start", ""), self.complete("agent", "start", "feat", "")))
        self.assertEqual({"--agent", "--from", "--file"}, set(self.complete("agent", "start", "-")))
        self.assertEqual(["agy", "claude", "codex", "opencode"], self.complete("agent", "start", "feat", "--agent", ""))
        self.assertIn("origin/main", self.complete("agent", "start", "feat", "--from", ""))
        self.assertEqual(["feat", "local-only", "main"], self.complete("agent", "start", "--agent", "codex", ""))
        for words in (("update", ""), ("update", "-"), ("agent", "ls", ""), ("agent", "mcp", ""), ("web", "url", "")):
            self.assertEqual([], self.complete(*words))
        # Outside a repository: open sessions; for rm, those of worktrees dev made.
        self.dev("wt", "open", "feat")
        self.assertEqual(["proj", "proj/feat"], self.complete("wt", "open", "", cwd=self.root))
        self.assertEqual(["proj/feat"], self.complete("wt", "close", "proj/", cwd=self.root))
        self.assertEqual(["proj/feat"], self.complete("wt", "rm", "", cwd=self.root))
        self.assertEqual([], self.complete("repo", "base", "", cwd=self.root))
        # The bash side hands dev the whole word even where bash splits at @, and trims the reply.
        second = self.second_checkout()
        self.dev("wt", "open", "y", cwd=second)
        (self.root / "bin/dev").symlink_to(DEV)
        script = (f'source {DEV.parent}/install/completion.bash; COMP_LINE="dev wt open proj@oth"; COMP_POINT=${{#COMP_LINE}}; '
                  f'COMP_WORDS=(dev wt open proj @ oth); COMP_CWORD=5; _dev; printf "%s\\n" "${{COMPREPLY[@]}}"')
        self.assertEqual("other/y\n", self.sh("bash", "-c", script).stdout)
        script = (f'source {DEV.parent}/install/completion.bash; COMP_LINE="dev wt close proj/"; COMP_POINT=${{#COMP_LINE}}; '
                  f'COMP_WORDS=(dev wt close proj/); COMP_CWORD=3; _dev; printf "%s\\n" "${{COMPREPLY[@]}}"')
        self.assertEqual("proj/feat\n", self.sh("bash", "-c", script).stdout)
        # dev web share <Tab> leaves the file to bash's own completion of file names: no candidates of dev's.
        script = (f'source {DEV.parent}/install/completion.bash; COMP_LINE="dev web share l"; COMP_POINT=${{#COMP_LINE}}; '
                  f'COMP_WORDS=(dev web share l); COMP_CWORD=3; _dev 2>/dev/null; echo "[${{COMPREPLY[*]}}]"')
        self.assertEqual("[]\n", self.sh("bash", "-c", script, cwd=self.main).stdout)

    def test_close_from_inside_the_session_moves_the_client_to_the_main_session(self):
        self.dev("wt", "open", "main")
        self.attach("proj")
        inside = self.inside_tmux()
        self.dev("wt", "open", "feat", env=inside)
        self.wait_for(lambda: self.client_session() == "proj/feat", "the switch to proj/feat")
        self.dev("wt", "close", env=inside)
        self.wait_for(lambda: self.client_session() == "proj", "the switch back to proj")
        self.assertFalse(self.has_session("proj/feat"))
        self.assertTrue(self.wt("feat").is_dir())

    def test_the_picker(self):
        picker = self.base_picker()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.assertIn(f"'={self.full('proj/feat')}'", self.dev(env=picker("proj/feat"), tty=True))
        self.assertIn(f"'={self.full('proj')}'", self.dev(cwd=self.wt("feat"), env=picker(str(self.main)), tty=True))
        # Nothing picked: cancelled, not an error.
        self.dev(env=picker("no such line"), tty=True)
        # Without a terminal fzf would wait on one nobody sees.
        self.assertIn("needs a terminal", self.dev(env=picker("proj/feat"), ok=False))
        self.dev("wt", "rm", env=picker("proj/feat"), tty=True)
        self.assertIsNone(self.entry(self.wt("feat")))

    def test_switching_the_client_and_rm_from_its_session(self):
        self.dev("wt", "open", "main")
        self.attach("proj")
        inside = self.inside_tmux()
        self.dev("wt", "open", "feat", env=inside)
        self.wait_for(lambda: self.client_session() == "proj/feat", "the switch to proj/feat")
        self.dev("wt", "rm", "feat", env=inside)
        self.wait_for(lambda: self.client_session() == "proj", "the switch back to proj")
        self.assertFalse(self.has_session("proj/feat"))


    # dev web share

    def fake_agent(self, name):
        """A script called name that runs dev web share, as an agent would, after writing its pid to <name>.pid."""
        agents = self.root / "agents"
        agents.mkdir(exist_ok=True)
        script = agents / name
        script.write_text(f'#!{sys.executable}\nimport os, subprocess, sys\nopen("{self.root}/{name}.pid", "w").write(str(os.getpid()))\n'
                          f'sys.exit(subprocess.run([sys.executable, "{DEV}", "web", "share", *sys.argv[1:]]).returncode)\n')
        script.chmod(0o755)
        return script

    def in_pane(self, name, command, cwd):
        """Run command, a dev web share argument list, in a new window of the session name, under the tests' tmux
        server and away from whatever runs the tests; returns (output, the window.pane it ran in)."""
        out, done = self.root / "pane.out", self.root / "pane.done"
        done.unlink(missing_ok=True)
        line = " ".join(f"'{word}'" for word in (sys.executable, str(DEV), *command))
        where = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{window_index}.#{pane_index}",
                        "-t", f"={self.full(name)}:", "-c", str(cwd),
                        f"{line} > '{out}' 2>&1; touch '{done}'").stdout.strip()
        self.wait_for(done.exists, f"{command} in a pane")
        return out.read_text(), where

    def test_share_from_a_shell_is_from_me_with_its_pane(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "report.txt").write_text("hello")
        out, where = self.in_pane("proj/feat", ["web", "share", "report.txt", "-m", "a note"], wt)
        [entry] = self.shared(wt)
        self.assertEqual({"time", "from", "file", "name", "size", "note", "pane"}, set(entry))
        self.assertEqual(("me", 5, "a note", where), (entry["from"], entry["size"], entry["note"], entry["pane"]))
        self.assertRegex(entry["file"], r"^\d{8}-\d{6}-report\.txt$")
        self.assertRegex(entry["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4}$")
        self.assertEqual("hello", (wt / ".dev/share" / entry["file"]).read_text())
        # The link: the page, at the address the terminal reached the machine at, and the file.
        self.assertTrue(out.strip().endswith(f":{self.port}/proj/feat/#{entry['file']}"), out)

    def test_share_names_the_agent_it_runs_under_with_its_session(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        forms = [("claude", "CLAUDE_CODE_SESSION_ID", "c1aude00-1111"),
                 ("codex", "CODEX_THREAD_ID", "c0dex000-2222"),
                 ("cursor-agent", "CURSOR_CONVERSATION_ID", "cursor00-3333"),
                 ("opencode", "OPENCODE_SESSION_ID", "0pencode-4444")]
        for name, variable, value in forms:
            with self.subTest(agent=name):
                self.sh(str(self.fake_agent(name)), "a.txt", cwd=wt, env={variable: value})
                entry = self.shared(wt)[-1]
                self.assertEqual((name.partition("-")[0], value), (entry["from"], entry["session"]))
                self.assertNotIn("pane", entry)
        # Without a session id in the environment, the agent's pid tells its sessions apart.
        self.sh(str(self.fake_agent("codex")), "a.txt", cwd=wt)
        entry = self.shared(wt)[-1]
        self.assertEqual(("codex", (self.root / "codex.pid").read_text().strip()), (entry["from"], entry["session"]))
        self.sh(str(self.fake_agent("agy")), "a.txt", cwd=wt)
        entry = self.shared(wt)[-1]
        self.assertEqual(("agy", (self.root / "agy.pid").read_text().strip()), (entry["from"], entry["session"]))
        # A script of yours that only begins like one is none.
        (self.root / "claude-ping.sh").write_text(f'"{sys.executable}" "{DEV}" web share a.txt\ntrue\n')
        self.sh("bash", str(self.root / "claude-ping.sh"), cwd=wt)
        self.assertEqual("me", self.shared(wt)[-1]["from"])
        # Claude Code's other *_SESSION_ID say nothing; --from and --session say otherwise.
        self.sh(str(self.fake_agent("claude")), "a.txt", "--from", "reviewer", "--session", "s-42", cwd=wt,
                env={"CLAUDE_CODE_SSE_SESSION_ID": "no"})
        entry = self.shared(wt)[-1]
        self.assertEqual(("reviewer", "s-42"), (entry["from"], entry["session"]))
        self.dev("web", "share", "a.txt", "--from", "codex", "--session", "s-7", cwd=wt)
        self.assertEqual(("codex", "s-7"), (self.shared(wt)[-1]["from"], self.shared(wt)[-1]["session"]))
        # From a shell in a pane, --session alone: still me, in that pane.
        _, where = self.in_pane("proj/feat", ["web", "share", "a.txt", "--session", "mine"], wt)
        entry = self.shared(wt)[-1]
        self.assertEqual(("me", "mine", where), (entry["from"], entry["session"], entry["pane"]))

    def test_share_does_not_tell_which_codex_sends_from_the_server_they_share(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")

        def told(name, program, args):
            """Whether the entry of a file shared by program, run with args under the agent name, has the agent's id."""
            script = self.fake_agent(program)
            script.write_text(script.read_text().replace("*sys.argv[1:]", '"a.txt"'))
            count = len(self.shared(wt)) if (wt / ".dev/share/log.jsonl").exists() else 0
            self.sh("herdr-core", "send", name, f"run {script} {args}", env=self.hc_env())
            self.wait_for(lambda: (wt / ".dev/ran_0.txt").exists(), "the file")
            (wt / ".dev/ran_0.txt").unlink()
            [entry] = self.shared(wt)[count:]
            self.assertEqual(program, entry["from"])
            return "agent" in entry

        name = self.start_agent(self.pane_of("proj/feat"), kind="codex")
        self.assertEqual([False, False, True], [told(name, "codex", args) for args in  # It runs under the codex.
                                                ("app-server", "-c a=b --enable x -v app-server", "'the app-server crashed'")])
        window = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/feat')}:", "-c",
                         str(wt)).stdout.strip()
        self.assertTrue(told(self.start_agent(window), "claude", "server"))  # A prompt, as Claude Code has no such server.

    def test_share_names_files_safely_and_never_twice(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "sub").mkdir()
        (wt / "sub/my shot (1).png").write_bytes(b"png")
        (wt / "sub/.env").write_text("x")
        # From a subdirectory, a path relative to it; the file lands in the worktree's .dev/share.
        self.dev("web", "share", "my shot (1).png", "--from", "codex", cwd=wt / "sub")
        self.dev("web", "share", ".env", "--from", "codex", cwd=wt / "sub")
        self.assertRegex(self.shared(wt)[0]["file"], r"^\d{8}-\d{6}-my_shot_1_\.png$")
        self.assertRegex(self.shared(wt)[1]["file"], r"^\d{8}-\d{6}-env$")
        self.assertFalse((wt / "sub/.dev").exists())
        # Shared at once, the same name twice gets two files, the second numbered when in the same second.
        (wt / "same.txt").write_text("same")
        runs = [subprocess.Popen([sys.executable, str(DEV), "web", "share", "same.txt", "--from", "codex"], cwd=wt,
                                 env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(4)]
        self.assertEqual([0] * 4, [run.wait(timeout=60) for run in runs])
        names = [e["file"] for e in self.shared(wt)[2:]]
        self.assertEqual(4, len(set(names)), names)
        for name in names:
            self.assertRegex(name, r"^\d{8}-\d{6}-same(-\d)?\.txt$")
            self.assertEqual("same", (wt / ".dev/share" / name).read_text())
        self.assertEqual([], list((wt / ".dev/share").glob("*.part")))
        # Refused outside a repository, and for a file that is not there.
        self.assertIn("not in a git repository, which dev web share needs",
                      self.dev("web", "share", str(wt / "same.txt"), cwd=self.root, ok=False))
        self.assertIn("cannot share nope.txt: No such file or directory", self.dev("web", "share", "nope.txt", cwd=wt, ok=False))

    def test_share_prints_the_page_link(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        self.assertEqual(f"{self.base()}/proj/feat/\n", self.dev("web", "url", cwd=self.wt("feat"), env=self.SSH))
        self.assertEqual(f"{self.base()}/proj/\n", self.dev("web", "url", env=self.SSH))
        # Without SSH_CONNECTION, the host name.
        local = f"http://{socket.gethostname()}:{self.port}/proj/\n"
        self.assertEqual(local, self.dev("web", "url"))
        # In a pane, its session's connection, which each attach updates, wins over the shell's, which may be stale.
        session = "=" + self.full("proj")
        pane = self.sh("tmux", "list-panes", "-s", "-t", session, "-F", "#{pane_id}").stdout.split()[0]
        inside = {**self.SSH, "TMUX_PANE": pane}
        self.sh("tmux", "set-environment", "-t", session, "SSH_CONNECTION", "192.0.2.10 41000 203.0.113.7 22")
        self.assertEqual(f"http://203.0.113.7:{self.port}/proj/\n", self.dev("web", "url", env=inside))
        # Attached locally since: tmux removes the session's, and the host name wins over the shell's.
        self.sh("tmux", "set-environment", "-t", session, "-r", "SSH_CONNECTION")
        self.assertEqual(local, self.dev("web", "url", env=inside))
        # A session that never had one: the shell's.
        self.sh("tmux", "set-environment", "-t", session, "-u", "SSH_CONNECTION")
        self.assertEqual(f"{self.base()}/proj/\n", self.dev("web", "url", env=inside))
        # IPv6, which the listener on 0.0.0.0 does not serve: the host name. IPv4 through an IPv6 socket: the IPv4.
        self.assertEqual(local, self.dev("web", "url", env={"SSH_CONNECTION": "2001:db8::10 41000 2001:db8::23 22"}))
        self.assertEqual(f"http://203.0.113.9:{self.port}/proj/\n",
                         self.dev("web", "url", env={"SSH_CONNECTION": "::ffff:192.0.2.10 41000 ::ffff:203.0.113.9 22"}))
        # A configured URL, a reverse proxy's, wins over all of them.
        self.configure("https://share.example.test/")
        self.assertEqual("https://share.example.test/proj/feat/\n", self.dev("web", "url", cwd=self.wt("feat"), env=self.SSH))
        (self.wt("feat") / "a.txt").write_text("a")
        out = self.dev("web", "share", "a.txt", "--from", "codex", cwd=self.wt("feat"), env=self.SSH)
        self.assertRegex(out, r"^https://share\.example\.test/proj/feat/#\d{8}-\d{6}-a\.txt\n$")

    def test_ls_l_gives_each_open_session_its_share_link(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        self.dev("wt", "close", "other")
        out = self.dev("wt", "ls", "-l", env=self.SSH)
        sections = {block.splitlines()[0]: block.splitlines()[1:] for block in out.split("\n\n")[1:]}
        self.assertEqual({self.full("proj/feat"): [f"  {self.base()}/proj/feat/"]}, sections)
        self.assertNotIn(self.base(), self.dev("wt", "ls", env=self.SSH))
        # Outside a repository too, above what a busy session runs.
        self.type_in_new_window("proj/feat", "sleep 300")
        lines = self.dev("wt", "ls", "-l", cwd=self.root, env=self.SSH).split("\n\n")[1].splitlines()
        self.assertEqual(f"  {self.base()}/proj/feat/", lines[1])
        self.assertRegex(lines[2], r"^  \d+\.\d+  sleep 300$")

    @real_server
    def test_what_an_agent_has_dev_start_does_not_carry_the_agents_marks(self):
        marks = {name: "x" for name in ("HC_TERMINAL_ID", "HC_SOCKET", "HC_SESSION", "HC_SCOPE", "CLAUDECODE", "AI_AGENT", "CLAUDE_PID",
                                        "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_MESSAGING_TOKEN", "CODEX_CI",
                                        "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CURSOR_CONVERSATION_ID", "OPENCODE", "ANTIGRAVITY_AGENT")}
        kept = {name: "x" for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
                                       "CLAUDE_CODE_EFFORT_LEVEL", "CODEX_API_KEY", "OPENCODE_CONFIG", "ANTHROPIC_MODEL", "HC_NOTES", "FOO")}
        self.agent_setup()
        self.dev("wt", "open", "feat1", env={**marks, **kept})  # Which starts the tmux server and the share server.
        self.sh("tmux", "respawn-pane", "-k", "-t", self.pane_of("proj/feat1"), f"env > {self.root}/shell; exec sh")
        self.wait_for(lambda: (self.root / "shell").exists() and "PATH=" in (self.root / "shell").read_text(), "the shell")
        served = ""
        if os.path.exists(f"/proc/{self.server_pid()}/environ"):
            served = Path(f"/proc/{self.server_pid()}/environ").read_text().replace("\0", "\n")
        for text in filter(None, ((self.root / "shell").read_text(), served)):
            found = {line.partition("=")[0] for line in text.splitlines()}
            self.assertEqual((set(), set()), (found & set(marks), set(kept) - found))

    def test_an_agent_runs_in_hc_with_its_panes_environment_and_none_of_the_server(self):
        self.agent_setup()
        self.dev("wt", "open", "feat1")
        self.start_agent(self.pane_of("proj/feat1"), prefix="export FOO=from-pane; ")
        agents = self.hc_live()
        self.assertEqual(1, len(agents))
        self.assertEqual("dev-claude-1", agents[0]["name"])
        env = (self.wt("feat1") / ".dev/agent_env.txt").read_text()
        self.assertIn("FOO=from-pane\n", env)
        self.assertIn(f"TMUX_PANE={self.pane_of('proj/feat1')}\n", env)
        # A second agent, from a pane without FOO: hc started with nothing of the first pane's shell.
        window = self.sh("tmux", "new-window", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/feat1')}",
                         "-c", str(self.wt("feat1"))).stdout.strip()
        self.sh("tmux", "send-keys", "-t", window, "unset FOO", "Enter")
        self.start_agent(window)
        self.assertEqual(["dev-claude-1", "dev-claude-2"], sorted(t["name"] for t in self.hc_live()))
        self.assertIn("FOO=\n", (self.wt("feat1") / ".dev/agent_env.txt").read_text())
        self.assertIn("claude: idle", self.dev("wt", "ls"))

    def test_rm_and_close_refuse_while_an_agent_runs_even_after_its_pane_is_gone_and_f_ends_it(self):
        self.agent_setup()
        self.dev("wt", "open", "feat1")
        full = self.full("proj/feat1")
        window = self.sh("tmux", "new-window", "-P", "-F", "#{pane_id}", "-t", f"={full}",
                         "-c", str(self.wt("feat1"))).stdout.strip()
        self.start_agent(window)
        self.sh("tmux", "kill-pane", "-t", window)
        time.sleep(0.5)
        self.assertEqual(1, len(self.hc_live()), "the agent outlives its pane")
        self.assertIn("no pane  proj-claude-feat1-1", self.dev("wt", "rm", "feat1", ok=False))
        self.assertTrue(self.wt("feat1").is_dir())
        out = self.dev("wt", "close", "feat1", ok=False)
        self.assertIn("claude", out)
        self.assertIn("no pane  proj-claude-feat1-1", out)
        self.dev("wt", "close", "-f", "feat1")
        self.wait_for(lambda: not self.hc_live(), "dev wt close -f to end the agent")

    @real_server
    def test_an_agent_that_runs_on_without_its_session_is_said_everywhere_and_can_be_shown_or_ended(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.start_agent(self.pane_of("proj/feat"))
        self.sh("tmux", "kill-pane", "-t", self.pane_of("proj/feat"))
        self.wait_for(lambda: not self.has_session("proj/feat"), "the session to go with its last pane")
        time.sleep(6)  # The share server looks every few seconds whether it is needed, and ends herdr-core with itself.
        self.assertEqual(1, len(self.hc_live()))
        self.assertEqual("no session claude: idle", self.ls()["proj/feat"]["state"])
        self.assertIn("no pane  proj-claude-feat-1  idle", self.dev("wt", "ls", "-l"))
        self.assertRegex(self.dev("wt", "ls", cwd=self.root), r"proj/feat .*no session claude: idle")
        for command in ("close", "rm"):
            said = self.dev("wt", command, "feat", ok=False)
            for part in ("no pane  proj-claude-feat-1  idle", "dev __attach", "dev wt close -f feat"):
                self.assertIn(part, said)
        self.assertIn("dev __attach proj-claude-feat-1", self.dev("wt", "open", "feat"))
        self.assertIn("no pane", self.dev("wt", "close", "feat", ok=False))
        # Its worktree gone too: nothing new is made under it.
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/feat')}")
        self.git("worktree", "remove", "-f", "-f", str(self.wt("feat")))
        self.assertIn("no worktree no session claude: idle", self.ls()["proj/feat"]["state"])
        for command in (["open", "feat"], ["rm", "feat"]):
            self.assertIn("dev wt close -f feat", self.dev("wt", *command, ok=False))
        self.assertFalse(self.wt("feat").exists())
        self.assertIn("ended proj-claude-feat-1", self.dev("wt", "close", "-f", "feat"))
        self.wait_for(lambda: not self.hc_live(), "the agent to end")
        self.assertIn("no open session", self.dev("wt", "close", "-f", "feat", ok=False))
        self.wait_for(lambda: self.server_pid() is None, "the server to end")

    def test_a_client_is_told_of_an_agent_without_a_pane_in_the_session_it_comes_to(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        window = self.sh("tmux", "new-window", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/feat')}").stdout.strip()
        self.start_agent(window, prefix=f"cd {self.wt('feat')}; ")
        self.sh("tmux", "kill-pane", "-t", window)
        self.dev("wt", "open", "main")
        self.attach("proj")
        self.dev("wt", "open", "feat", env=self.inside_tmux())
        self.wait_for(lambda: "dev __attach proj-claude-feat-1" in self.sh("tmux", "show-messages").stdout, "the message")
        self.assertEqual("proj/feat", self.client_session())

    def test_repositories_whose_names_give_one_session_name_are_told_apart(self):
        repos = [self.root / name for name in ("my.app", "my-app")]
        for repo in repos:
            self.sh("git", "clone", "-q", "origin.git", repo.name)
            self.dev("wt", "open", "work", cwd=repo)
        parent = re.sub(r"[^A-Za-z0-9_@+-]", "-", self.root.name)
        self.assertEqual({"my-app/work", f"my-app@{parent}/work"}, {name[3:] for name in self.sessions()})
        self.assertIn(str(repos[0]), self.dev("repo", "name", "my-app", cwd=self.main, ok=False))

    def test_a_session_of_the_same_name_in_another_repository_is_left_alone(self):
        """As two had one name given by hand, or by git config."""
        repos = [self.root / name for name in ("my.app", "my-app")]
        for repo in repos:
            self.sh("git", "clone", "-q", "origin.git", repo.name)
            self.git("config", "dev.name", repo.name, where=repo)
        self.dev("wt", "open", "work", cwd=repos[0])
        self.dev("wt", "open", "work", cwd=repos[1], ok=False)
        self.assertFalse((self.wt("x").parent.parent / "my-app").exists())  # Refused before anything is made.
        self.dev("wt", "close", "work", cwd=repos[0])
        self.dev("wt", "open", "work", cwd=repos[1])
        self.dev("wt", "close", "work", cwd=repos[1])
        self.assertIn("several worktrees", self.dev("wt", "open", "my-app/work", cwd=self.root, ok=False))
        self.dev("wt", "open", "work", cwd=repos[0])
        opened = [line.split()[0] for line in self.dev("wt", "ls", "-a").splitlines() if "my-app/work" in line]
        self.assertEqual(["d", "m"], sorted(first[0] for first in opened))
        for command in (["open", "work"], ["close", "work"], ["close", "-f", "work"]):
            self.dev("wt", *command, cwd=repos[1], ok=False)
        self.dev("wt", "rm", "work", cwd=repos[1])
        self.assertTrue(self.has_session("my-app/work"))

    def test_only_worktrees_dev_opens_are_offered(self):
        self.dev("wt", "open", "feat")
        self.git("worktree", "add", "-q", "-b", "own", str(self.root / "own"))
        picker = self.base_picker()
        for args in ([], ["wt", "rm"]):
            self.dev(*args, env=picker("no such line"), tty=True)
            self.assertNotIn("own", self.saw.read_text().replace(str(self.root), ""))
            self.assertIn("feat", self.saw.read_text())
        self.assertEqual("feat", self.dev("__complete", "wt", "rm", "").strip())
        self.assertEqual("not managed by dev", self.ls()["proj/own"]["state"])

    def test_what_the_system_refuses_is_said_in_a_line(self):
        locks = self.home / ".local/share/dev-cli/locks"
        shutil.rmtree(locks)
        locks.write_text("no folder")
        said = self.dev("wt", "open", "feat", ok=False)
        self.assertEqual(1, len(said.splitlines()), said)
        self.assertIn("dev-cli/locks", said)

    def test_close_goes_by_the_folder_as_rm_does(self):
        self.dev("wt", "open", "feat/x")
        self.sh("git", "-C", str(self.wt("feat_x")), "switch", "-q", "-c", "other")
        self.assertIn("dev wt close feat_x", self.dev("wt", "close", "feat/x", ok=False))
        self.dev("wt", "close", "feat_x")
        self.assertFalse(self.has_session("proj/feat_x"))

    def test_an_agent_runs_as_it_is_off_a_terminal_and_starts_no_hc(self):
        self.agent_setup()
        self.dev("wt", "open", "feat1")
        env = {**self.inside_tmux(), "TMUX_PANE": self.pane_of("proj/feat1")}
        result = self.sh(sys.executable, str(DEV), "__agent", "claude", "--version", cwd=self.wt("feat1"), env=env)
        self.assertEqual("fake claude 1.0\n", result.stdout)
        self.assertFalse(Path(self.hc_env()["HC_SOCKET"]).exists())


if __name__ == "__main__":
    unittest.main()
