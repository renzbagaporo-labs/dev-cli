"""dev share: sharing a file, from the agent dev runs under or from you."""

from pathlib import Path
from urllib.parse import quote

from common.caller import caller, for_agent, here, shared_by, within
from common.login import stored, upload_key
from common.repositories import require_repo
from common.runtime import Fail, run
from common.sessions import dev_sessions, session
from common.sharing import open_file, page_url, share_file, start_server


def cmd_share(file, note, sender, given_session, curl):
    me = caller() if file else None
    if for_agent():  # Not by git, which an agent can have name any folder.
        own = me["worktree"] if me and me.get("id") else ""
        name, top = next(((name, Path(path)) for _, name, path in dev_sessions() if name == own), (own, None)) if own else here()
        if not top:
            raise Fail("where you work, dev has no open session, so there is no page for the file")
    else:
        main = require_repo("dev share")
        top = Path(run("git", "rev-parse", "--show-toplevel").stdout.strip())
        name = session(main, top)
    if dev_sessions():
        start_server()  # For a session opened before dev had it, or a server that died.
    url = page_url(name)
    if curl:
        password = stored()
        key = f"-H 'Authorization: Bearer {upload_key(password)}' \\\n  " if password else ""
        return print(f"curl {key}--data-binary @FILE \\\n  '{url}upload?name=FILE'")
    if file is None:
        return print(url)
    try:
        with open_file(file, within(me)) as src:
            entry = share_file(top, src, file.name, note, linked=not for_agent(), **{
                **shared_by(me), **({"sender": sender, "agent": ""} if sender else {}),
                **({"session": given_session} if given_session else {})})
    except OSError as error:
        raise Fail(f"cannot share {file}: {error.strerror or error}")
    print(f"{url}#{quote(entry['file'])}")
