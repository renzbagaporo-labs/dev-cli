// Has an OpenCode that dev started say what it does, as Claude Code, Codex and Antigravity do by themselves: idle, working, or
// blocked, waiting for you, in the terminal's own language for that (OSC 7501); and which session is on its screen, which
// nothing else tells. dev names tui.json, beside this, in OPENCODE_TUI_CONFIG for that one run; no settings are changed.

const EVERY = 200 // ms; reading what OpenCode has in memory.

function shown(api) {
  let at = api.route.current
  if (at.name !== "session" && at.params?.returnRoute) at = at.params.returnRoute // As over a session, the diff viewer.
  return at.name === "session" ? at.params?.sessionID : undefined
}

function report(api) {
  const session = shown(api)
  // Only from its first screen it is known that there is none; what others there are, a later OpenCode knows.
  if (!session) return `state=idle:app=opencode:msg=${btoa(api.route.current.name === "home" ? "no session" : "unknown")}`
  const { state } = api
  const kind = state.session.permission(session)?.length ? "permission" : state.session.question(session)?.length ? "question" : ""
  const busy = ["busy", "retry"].includes(state.session.status(session)?.type)
  // A subagent's session, which you can look at, is of the one that started it, and that is the one to go on with.
  let own = session
  for (let up; (up = state.session.get(own)?.parentID); ) own = up
  return `state=${kind ? `blocked:kind=${kind}` : busy ? "working" : "idle"}:app=opencode:msg=${btoa(own)}`
}

export default {
  id: "dev",
  tui: async (api) => {
    let last = ""
    const look = () => {
      try {
        const now = report(api)
        if (now !== last) api.renderer.writeOut(`\x1b]7501;${now}\x1b\\`)
        last = now
      } catch {} // Never a reason for OpenCode not to run.
    }
    const timer = setInterval(look, EVERY)
    api.lifecycle.onDispose(() => clearInterval(timer))
  },
}
