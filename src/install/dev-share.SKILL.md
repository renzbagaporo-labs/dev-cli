---
name: dev-share
description: "Pass files between the developer's browser and this dev worktree through its share page. Use when the developer says they shared, pasted, dropped, uploaded or sent something, mentions the share page, or refers to a screenshot or file they sent: read the end of .dev/share/log.jsonl and open the file by its path. Use too when you have something worth seeing rather than reading in the terminal, such as an image, a plot, a table, a report or a long log, or the developer asks to see a file: run dev web share <file> -m <note> and put the link it prints in your reply."
---

# Sharing files with the developer

The developer works over ssh and cannot paste files into this terminal. Each
`dev` session has a share page in their browser; files go both ways through
the worktree's `.dev/share/`.

## They sent something

```bash
tail -n 5 "$(git rev-parse --show-toplevel)/.dev/share/log.jsonl"
```

Each line is JSON: `time`, `from`, `file`, `name`, `size`, `note`. `"from": "me"` is
the developer, and their latest such line is what they mean; `note` is their
message. A line with `to_name` came with a message to that one agent, so pass over
it unless you got that message. Open `.dev/share/<file>` by that path, an image with
your image reader. When nothing is there, `dev web url` prints the page's link to
give them.

## Showing them something

```bash
dev web share <file> -m "<what it is, in a line>"
```

It copies the file into `.dev/share/` and prints its link on the page: put
that link in your reply. Share the file itself, a PNG, CSV or TSV, Markdown,
HTML, PDF or log, rather than describing it; the page previews and copies
these. A Mermaid fence in Markdown renders as a diagram, with the original
text in Source. For other visuals, share an SVG or one self-contained HTML
page: its scripts run, but it may load only scripts, styles and fonts
from cdn.jsdelivr.net, cdnjs.cloudflare.com, unpkg.com and Google Fonts, and
cannot fetch anything, so put its data inline. It can still navigate itself
away, taking its content along: never put scripts or markup copied from the
web in a page that also holds anything private.
