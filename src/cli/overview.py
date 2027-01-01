"""dev -a: every repository's worktrees with their agents, a list that keeps itself up to date and goes where you choose."""

import contextlib
import locale
import os
import sys
import textwrap
import threading
import time
import unicodedata
from pathlib import Path

from cli.restore import asked, did, opened, size, when
from cli.worktrees import enter, exclude_dev, open_worktree, reopened
from common.agents import HcDown, hc_call
from common.blocked import who_wait
from common.layouts import pending
from common.names import cmd_attach, started_by
from common.renames import settled
from common.repositories import configured_name, find, main_checkout, owner, repo, worktrees
from common.runtime import ENTRY, Fail, slug, tmux
from common.sessions import client_session, is_dev_session, keyed
from common.tree import Tree

EVERY = 2  # Seconds between two looks at the agents.
STATES = {"blocked": "yellow", "not begun": "yellow", "working": "cyan"}
WAITS = "blocked", "not begun"  # The states that wait for you.


class Feed:
    """What the list shows, asked for by a thread of its own, so that nothing that is slow to answer holds up a key."""

    def __init__(self):
        self.tree, self.worktrees, self.unsure = Tree(patience=1), None, ""
        self.wanted, self.screen = None, (None, [])  # What the preview is to show, and (what it shows, its lines).
        # This pane, but not in a popup, which has what it was opened over.
        self.own = pane if (pane := os.environ.get("TMUX_PANE", "")) and tmux(
            "display-message", "-p", "-t", pane, "#{pane_tty}", check=False).stdout.strip() == os.ttyname(0) else ""
        self.wake, self.fresh = threading.Event(), threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        due = 0
        while True:
            if (wanted := self.wanted) != self.screen[0]:
                self.preview(wanted)
            if time.monotonic() >= due:
                try:
                    unsure = self.tree.look()["unsure"]
                    self.unsure = unsure and f"{unsure}: the agents are those last seen"
                    self.worktrees = worktrees_of(self.tree)
                except Exception as error:  # Said in the list, which goes on with what it had.
                    self.worktrees, self.unsure = self.worktrees or [], str(error) or type(error).__name__
                due = time.monotonic() + EVERY
                self.fresh.set()
                self.preview(self.wanted)
            self.wake.wait(max(0, due - time.monotonic()))
            self.wake.clear()

    def preview(self, wanted):
        """Read the screen of wanted: ("agent", its name in herdr-core), ("pane", its tmux id), ("session", its name) or None."""
        text, (kind, name) = "", wanted or ("", "")
        with contextlib.suppress(Fail, HcDown, ValueError):  # It ended, or herdr-core does not answer, which the list says.
            if kind == "agent":
                text = hc_call("terminal.read", timeout=1, terminal=name).get("text") or ""
            elif target := name if kind == "pane" else kind and (full := keyed(name)) and f"={full}:":
                if self.own and tmux("display-message", "-p", "-t", target, "#{pane_id}", check=False).stdout.strip() == self.own:
                    text = "dev -a runs in this pane"
                else:
                    text = tmux("capture-pane", "-p", "-t", target, check=False).stdout
        self.screen = wanted, [plain(line) for line in text.rstrip().splitlines()]
        self.fresh.set()

    def show(self, wanted):
        if wanted != self.wanted:
            self.wanted = wanted
            self.wake.set()


def worktrees_of(tree):
    """The worktrees a Tree has seen, each {repo, name, label, main, folder, listed, open, gone, agents}, with those that only
    agents are left of, which are not listed; gone is one without a session and a folder. In the order they are shown:
    with a blocked agent, any other that is open or has an agent, closed."""
    found = [{"repo": repo_name, "name": name, "label": branch, "main": is_main, "folder": folder, "listed": True}
             for repo_name, rows in tree.shown.items() for name, branch, folder, is_main in rows]
    for name in tree.agents.keys() - {one["name"] for one in found}:
        first, _, rest = name.partition("/")
        found.append({"repo": next((repo_name for repo_name in [*tree.shown, *tree.failed] if slug(repo_name) == first), first), "name": name,
                      "label": rest or name, "main": False, "folder": tree.agents[name][0]["folder"], "listed": False})
    probed = {}
    for one in found:
        one["open"], one["agents"], one["failed"] = one["name"] in tree.live, tree.agents.get(one["name"], []), False
        waits = one["listed"] and pending(one["folder"], one["open"], probed)
        one["waits"] = f"{', '.join(filter(None, (when(waits), did(waits['windows']))))}: {size(waits['windows'])}" if waits else ""
        one["cut"] = bool(waits) and not waits.get("closed")
        one["gone"] = not one["open"] and not os.path.isdir(one["folder"])
    # One whose worktrees could not be listed is not one without: a row says so, and nothing else.
    found += [{"repo": name, "name": slug(name), "label": "worktrees not listed", "main": False, "folder": "", "listed": False,
               "open": False, "agents": [], "failed": True, "gone": True, "waits": "", "cut": False} for name in tree.failed if not tree.repos.get(name)]
    ranks = {}
    for one in found:
        one["agents"] = sorted(one["agents"], key=lambda agent: agent["state"] not in WAITS)
        waits = any(agent["state"] in WAITS for agent in one["agents"])
        one["rank"] = 0 if waits else 1 if one["open"] or one["agents"] or one["failed"] else 2
        ranks[one["repo"]] = min(one["rank"], ranks.get(one["repo"], 2))
    return sorted(found, key=lambda one: (one["rank"] == 2, one["rank"] == 2 and not one["cut"], one["rank"] < 2 and ranks[one["repo"]], one["repo"].casefold(),
                                          one["repo"], one["rank"], not one["main"], one["label"].casefold(), one["name"]))


def rows_of(worktrees, words=(), keep=None):
    """The rows of the list, each {key, hit, worktree, agent}: a heading, whose key is None, over a repository's worktrees,
    and each worktree over its agents. With words, those that have each of them, and what is above one; the row with the
    key keep all the same. hit tells those that have them from those above one."""
    rows, heading = [], None
    has = lambda *text: all(word in " ".join(text).lower() for word in words)
    for one in worktrees:
        said = one["repo"], one["name"], one["label"], "" if one["open"] else "no session" if one["agents"] else "closed, cut off" if one["cut"] else "closed"
        own = {"key": ("worktree", one["repo"], one["name"]), "hit": has(*said), "worktree": one, "agent": None}
        if one["gone"]:
            own["key"], own["hit"] = None, False  # There is nothing to go to but its agents.
        under = [{"key": ("agent", one["repo"], one["name"], agent["ref"] or agent["at"]), "worktree": one, "agent": agent,
                  "hit": has(*said, *(agent[of] for of in ("kind", "name", "title", "state")), "" if agent["pane"] else "no window")}
                 for agent in one["agents"]]
        under = [row for row in under if row["hit"] or row["key"] == keep]
        if own["hit"] or under or one["failed"] and has(*said) or own["key"] and own["key"] == keep:
            if heading != (heading := (one["repo"], one["rank"] == 2 and (", cut off" if one["cut"] else ", closed"))):
                rows.append({"key": None, "hit": False, "worktree": one, "agent": None, "heading": one["repo"] + (heading[1] or "")})
            rows += [own, *under]
    return rows


def first_choice(rows, here, words):
    """The key of the row to begin with: the first that has the words; without words a blocked agent, else the worktree
    here, the name of the session dev runs in."""
    chosen = [row for row in rows if row["key"] and row["hit"]]
    likely = [] if words else [row for row in chosen if row["agent"] and row["agent"]["state"] in WAITS] or \
        [row for row in chosen if row["worktree"]["name"] == here and not row["agent"]]
    return next((row["key"] for row in likely or chosen), None)


def place(rows, chosen, was):
    """Where the row with the key chosen is; when it went, its worktree's, else the nearest to was, where it was. None
    without a row to choose."""
    keys = [row["key"] for row in rows]
    for key in filter(None, (chosen, chosen and ("worktree", *chosen[1:3]))):
        if key in keys:
            return keys.index(key)
    return min((at for at, key in enumerate(keys) if key), key=lambda at: abs(at - was), default=None)


def wide(char):
    return 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1


def fit(text, width):
    """text in at most so many columns of a terminal, with an ellipsis for what is cut."""
    if sum(map(wide, text)) <= width:
        return text
    kept, left = "", width - 1
    for char in text:
        left -= wide(char)
        if left < 0:
            break
        kept += char
    return kept + "\N{HORIZONTAL ELLIPSIS}" if width > 0 else ""


def plain(text):
    """A line of an agent's screen without what a terminal would act on."""
    return "".join(c for c in text.expandtabs() if unicodedata.category(c)[0] != "C")


class List:
    """The list on the terminal, with what was typed and the choice. curses sends the terminal only what changed."""

    def __init__(self, curses, window, feed, here, ours):
        self.curses, self.window, self.feed, self.here, self.ours = curses, window, feed, here, ours
        self.typed, self.chosen, self.at, self.top, self.rows = "", None, 0, 0, []
        self.fits = None  # (the choice, whether it has the words): False once it had, "told" once that kept Enter from going there.
        self.worktrees, self.drawn = None, None  # Those the rows are of, and the choice shown, as [key], once they are.
        self.styles = {"": 0, "bold": curses.A_BOLD, "dim": curses.A_DIM, "chosen": curses.A_REVERSE}
        colours = {"yellow": curses.COLOR_YELLOW, "cyan": curses.COLOR_CYAN, "red": curses.COLOR_RED}
        coloured = curses.has_colors() and not os.environ.get("NO_COLOR")
        if coloured:
            curses.start_color()
            curses.use_default_colors()
        for number, (name, colour) in enumerate(colours.items(), 1):
            if coloured:
                curses.init_pair(number, colour, -1)
            self.styles[name] = curses.color_pair(number) if coloured else curses.A_BOLD
        curses.raw()  # Ctrl-C leaves as Escape does.
        curses.nonl()
        window.keypad(True)
        window.timeout(100)

    def choose(self):
        """(the worktree, its agent or None) chosen with Enter, None when you leave."""
        waiting = []  # Keys typed before there was a list.
        self.draw()
        while True:
            try:
                waiting.append(self.window.get_wch())
            except self.curses.error:
                pass
            if {"\x1b", "\x03", "\x04", "\x07"} & {*waiting}:
                return None
            fresh = self.feed.fresh.is_set()
            self.feed.fresh.clear()
            if not fresh and not waiting or self.feed.worktrees is None:
                continue
            self.arrange()
            # Its row went, and another has been chosen that nobody has seen chosen: Enter was not meant for that.
            moved = self.drawn and self.drawn != [self.chosen]
            for key in waiting:
                if key in ("\r", "\n", self.curses.KEY_ENTER):
                    if self.fits == (self.chosen, False):  # As when an agent among the blocked has gone on by itself.
                        self.fits = self.chosen, "told"
                    elif not moved and self.rows and self.rows[self.at]["key"]:
                        return self.rows[self.at]["worktree"], self.rows[self.at]["agent"]
                else:
                    self.press(key)
            waiting = []
            self.draw()

    def press(self, key):
        """Take a key other than Enter and those that leave."""
        curses = self.curses
        steps = {curses.KEY_UP: -1, "\x10": -1, curses.KEY_BTAB: -1, curses.KEY_DOWN: 1, "\x0e": 1, "\t": 1,
                 curses.KEY_PPAGE: -self.height(), curses.KEY_NPAGE: self.height()}
        if key in steps:
            places = [at for at, row in enumerate(self.rows) if row["key"]]
            if self.at in places:
                there = places.index(self.at) + steps[key]
                self.at = places[max(0, min(there, len(places) - 1))]
                self.chosen = self.rows[self.at]["key"]
            return self.arrange()
        if key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            typed = self.typed[:-1]
        elif key == "\x15":  # Ctrl-U.
            typed = ""
        elif key == "\x17":  # Ctrl-W.
            typed = self.typed.rstrip().rpartition(" ")[0]
        elif isinstance(key, str) and key.isprintable():
            typed = self.typed + key
        else:
            return
        if typed != self.typed:
            self.typed, self.chosen, self.top = typed, None, 0
            self.arrange()

    def arrange(self):
        """The rows by what there is now, the choice where it was: on the same row, in the same line of the screen."""
        words = self.typed.lower().split()
        self.worktrees = self.feed.worktrees
        self.rows = rows_of(self.worktrees, words, self.chosen)
        fresh = not self.chosen
        self.chosen = self.chosen or first_choice(self.rows, self.here, words)
        at = place(self.rows, self.chosen, self.at)
        if at is None:
            self.at = self.top = 0
            return self.feed.show(None)
        height = self.height()
        line = max(0, min(at if fresh else self.at - self.top, height - 1))
        self.at, self.chosen = at, self.rows[at]["key"]
        if self.rows[at]["hit"]:
            self.fits = self.chosen, True
        elif self.fits == (self.chosen, True):
            self.fits = self.chosen, False
        # The headings of the choice are in view with it, where they fit, and no more is empty than need be.
        above = at
        while above and self.rows[above]["agent"]:
            above -= 1
        while above and not self.rows[above - 1]["key"]:
            above -= 1
        self.top = max(0, min(at - line, len(self.rows) - height, above if at - above < height else at))
        worktree, agent = self.rows[at]["worktree"], self.rows[at]["agent"]
        if self.shape()[2] is None:
            self.feed.show(None)
        elif agent:
            self.feed.show(("agent", agent["ref"]) if agent["ref"] else ("pane", agent["at"].partition(".")[2]))
        else:
            self.feed.show(("session", worktree["name"]) if worktree["open"] else None)

    def shape(self):
        """(lines of the list, its columns, first line of the preview, its first column, lines of the foot). The preview is
        beside the list on a wide terminal, under it on a high one, and else nowhere: its first line is None."""
        lines, columns = self.window.getmaxyx()
        foot = min(3 if columns < 80 else 2, max(0, lines - 6))
        if columns >= 100:
            return lines - 1 - foot, min(columns * 2 // 5, 70), 1, min(columns * 2 // 5, 70) + 2, foot
        if lines >= 30:
            height = (lines - 1 - foot) * 3 // 5
            return height, columns, height + 2, 0, foot
        return max(1, lines - 1 - foot), columns, None, 0, foot

    def height(self):
        return self.shape()[0]

    def put(self, line, column, text, style="", width=None):
        text = fit(text, self.window.getmaxyx()[1] - column if width is None else width)
        try:
            self.window.addstr(line, column, text, self.styles[style] if isinstance(style, str) else style)
        except self.curses.error:
            pass  # The last cell of the terminal, or one that has just become smaller.

    def draw(self):
        height, width, preview, side, foot = self.shape()
        lines, columns = self.window.getmaxyx()
        self.window.erase()
        worktrees = self.worktrees
        self.drawn = None if worktrees is None else [self.chosen]
        for line, row in enumerate(self.rows[self.top:self.top + height], 1):
            self.draw_row(line, width, row, line - 1 + self.top == self.at)
        if not self.rows:
            self.put(1, 2, "looking for worktrees and agents" if worktrees is None else
                     "nothing has these words" if self.typed.strip() else "no repository yet: dev wt open <branch> in one names it", "dim")
        if preview is not None:
            if side:
                for line in range(1, height + 1):
                    self.put(line, side - 2, "\N{BOX DRAWINGS LIGHT VERTICAL}", "dim")
            else:
                self.put(preview - 1, 0, "\N{BOX DRAWINGS LIGHT HORIZONTAL}" * columns, "dim")
            room = lines - foot - preview
            # Its end, where an agent asks. That of the last choice stands until the new one's is there.
            for line, text in enumerate(self.feed.screen[1][-room:] if room > 0 else [], preview):
                self.put(line, side, text)
        said = " ".join([*([self.feed.unsure] if self.feed.unsure else []), *(
            f"The worktrees of {name} could not be listed: {why}" for name, why in self.feed.tree.failed.items())])
        text = [line for part in (said, self.about()) for line in textwrap.wrap(part, columns - 1, break_on_hyphens=False)][:foot]
        for line, words in enumerate(text, lines - foot):
            self.put(line, 0, words, "red" if said and line == lines - foot else "dim")
        count = who_wait([agent["state"] for one in worktrees or [] for agent in one["agents"]])
        self.put(0, columns - len(count), count, "yellow")
        room = columns - len(count) - 4
        typed = self.typed
        while sum(map(wide, typed)) > room > 0:  # Its end is what you type at.
            typed = typed[1:]
        self.put(0, 0, "> ", "bold")
        self.put(0, 2, typed)
        self.window.move(0, min(columns - 1, 2 + sum(map(wide, typed))))
        self.window.refresh()

    def draw_row(self, line, width, row, chosen):
        one, agent, right = row["worktree"], row["agent"], ("", "")
        if row.get("heading"):
            return self.put(line, 0, row["heading"], "bold", width)
        if agent:
            kinds = max(len(other["kind"]) for wt in self.worktrees for other in wt["agents"])
            left = f"    {agent['kind']:<{kinds}} {agent['short'] or agent['title']}"
            lost = one["open"] and not agent["pane"]
            right = agent["state"] + (", no window" if lost else ""), "red" if lost else STATES.get(agent["state"], "dim")
        else:
            if one["failed"]:
                return self.put(line, 2, one["label"], "red", width - 2)
            left = ("\N{BLACK CIRCLE} " if one["name"] == self.here else "  ") + one["label"]
            if one["agents"] and not one["open"]:
                right = "no worktree" if one["gone"] else "no session", "red"
            elif one["waits"]:
                right = "cut off" if one["cut"] else "closed by you", "yellow" if one["cut"] else "dim"
        room = width - len(right[0]) - 2
        left = fit(left, room)
        if chosen:
            self.put(line, 0, " " * width, "chosen", width)
        reverse = self.styles["chosen"] if chosen else 0
        self.put(line, 0, left, reverse, room)
        if agent and not chosen:
            self.put(line, 4, fit(agent["kind"], room - 4), "dim")
        self.put(line, width - len(right[0]) - 1, right[0], self.styles[right[1]] | reverse)

    def about(self):
        """What the foot says of the choice: what the row leaves out, and what can be done where Enter does something else."""
        if not self.rows or not self.rows[self.at]["key"]:
            return ""
        one, agent = self.rows[self.at]["worktree"], self.rows[self.at]["agent"]
        if self.fits and self.fits[0] == self.chosen and self.fits[1] in (False, "told"):
            again = "Enter goes there all the same" if self.fits[1] else "Enter twice goes there all the same"
            return f"{agent['name'] or agent['kind'] if agent else one['name']} has no longer what you typed{', it is ' + agent['state'] if agent else ''}. {again}."
        if not agent:
            waits = f": {one['waits']} to restore, which Enter asks about" if one["waits"] else ""
            return one["name"] + (", the session you are in" if one["name"] == self.here else "") + waits
        if agent["pane"]:
            return (agent["name"] or agent["kind"]) + (f": {agent['title']}" if agent["title"] else "") + started_by(agent)
        if one["open"]:
            return "It is in no window: Enter opens one for it."
        ours = one["repo"] == self.ours and not one["label"].startswith("detached ")
        close = f"dev wt close -f {one['label']}" if ours else f"Outside a repository, dev wt close -f {one['name']}"
        way = "Enter shows it in this terminal" if one["gone"] else "Enter opens a session with a window for it"
        return f"{way}. {close} ends {'it' if len(one['agents']) == 1 else 'every agent there'}."


def choose(here, ours):
    """What List.choose gives, on this terminal."""
    try:
        import curses
    except ImportError:
        raise Fail("this Python has no curses, which dev -a needs")
    for name in ("", "C.UTF-8", "UTF-8"):  # curses goes by it; the one of an ssh client may not be installed here.
        with contextlib.suppress(locale.Error):
            locale.setlocale(locale.LC_CTYPE, name)
            if locale.nl_langinfo(locale.CODESET).upper() == "UTF-8":
                break
    os.environ.setdefault("ESCDELAY", "100")  # Milliseconds that tell Escape from a key that begins with one.
    try:
        curses.setupterm()  # initscr would end dev without one it knows.
        window = curses.initscr()
    except curses.error as error:
        raise Fail(f"the terminal {os.environ.get('TERM', '')!r} cannot show a list: {error}")
    try:
        curses.noecho()
        return List(curses, window, Feed(), here, ours).choose()
    finally:
        curses.endwin()


def session_of(one):
    """The session of the worktree one, opened as dev wt open <branch> does."""
    main, folder = owner(one["repo"]), one["folder"]
    if main and one["listed"] and not one["main"] and not one["label"].startswith("detached "):
        said = asked(one["name"], folder)
        exclude_dev(main)
        with settled(main, Path(folder).name):
            if find(worktrees(main), folder) and os.path.isdir(folder):  # Else it would be made again.
                return opened(one["name"], open_worktree(main, one["label"], None), said)
    elif main:
        return reopened(main, one["name"], folder)
    elif os.path.isdir(folder):
        return opened(one["name"], folder, asked(one["name"], folder))
    raise Fail(f"{one['name']} is there no more: {folder} was removed meanwhile")


def cmd_overview():
    ours = ""
    with contextlib.suppress(Fail, OSError):  # The list opens anywhere, also where dev wt open <branch> would refuse.
        if (main := main_checkout(repair=False)) and configured_name(main):  # Looking names and repairs nothing.
            ours = repo(main)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Fail("dev -a needs a terminal; dev wt ls -a lists the same, and dev wt open <repo>/<name> outside a repository opens one")
    here = client_session() or ""
    if not (choice := choose(here[3:] if is_dev_session(here) else "", ours)):
        return
    one, agent = choice
    full = keyed(one["name"])
    if agent and not agent["pane"] and not full and one["gone"]:
        return cmd_attach(agent["ref"])
    full, at = full if full and (agent or not one["waits"]) else session_of(one), agent["at"] if agent else ""
    if agent and not agent["pane"]:
        at = tmux("new-window", "-d", "-P", "-F", "#{window_id}.#{pane_id}", "-t", f"={full}:", "-c", one["folder"],
                  sys.executable, str(ENTRY), "__attach", agent["ref"]).stdout.strip()
    enter(full, one["folder"], at, said="")
