// Has an OpenCode that dev started say what it does, as Claude Code, Codex and Antigravity do by themselves: idle, working, or
// blocked, waiting for you, in the terminal's own language for that (OSC 7501); and which session is on its screen, which
// nothing else tells. And has it take what dev tell sends, by a socket that only you can open. dev names tui.json, beside this,
// in OPENCODE_TUI_CONFIG for that one run; no settings are changed.

import { chmodSync, rmSync, statSync } from "node:fs"
import { createServer } from "node:net"
import { dirname, join } from "node:path"

const EVERY = 200 // ms; reading what OpenCode has in memory.
const SEEN = 5000 // ms OpenCode has to put a message in the session.

function shown(api) {
  let at = api.route.current
  if (at.name !== "session" && at.params?.returnRoute) at = at.params.returnRoute // As over a session, the diff viewer.
  return at.name === "session" ? at.params?.sessionID : undefined
}

// A subagent's session, which you can look at, is of the one that started it, and that is the one to go on with.
function first(api, session) {
  for (let up; (up = api.state.session.get(session)?.parentID); ) session = up
  return session
}

function report(api) {
  const session = shown(api)
  // Only from its first screen it is known that there is none; what others there are, a later OpenCode knows.
  if (!session) return `state=idle:app=opencode:msg=${btoa(api.route.current.name === "home" ? "no session" : "unknown")}`
  const { state } = api
  const kind = state.session.permission(session)?.length ? "permission" : state.session.question(session)?.length ? "question" : ""
  const busy = ["busy", "retry"].includes(state.session.status(session)?.type)
  return `state=${kind ? `blocked:kind=${kind}` : busy ? "working" : "idle"}:app=opencode:msg=${btoa(first(api, session))}`
}

// Put the text in the session as a prompt of its own, the draft left alone, and say what became of it: "came", "unseen" when
// nothing tells, or why it was not sent. OpenCode reads it at once, or at the next step of the turn at work.
async function take(api, { session, text }) {
  const { client, state } = api
  // Only what says whom it is from, so that nothing passes for what you typed.
  if (typeof text !== "string" || !text.startsWith("Message from ")) return "unsigned"
  const asked = (await Promise.all([client.permission.list(), client.question.list()])).flatMap(({ data }) => data)
  const own = shown(api) && first(api, shown(api))
  if (!own || own !== session) return "another"
  // Also of a subagent. Should you refuse what is asked, the turn ends and what came meanwhile is not read.
  if (asked.some(({ sessionID }) => first(api, sessionID) === own)) return "blocked"
  const { agent, model, revert } = state.session.get(own)
  if (revert) return "undone" // OpenCode deletes what you undid at the next prompt, and /redo is no more.
  if (!agent || !model) return "unknown"
  let off, timer
  const seen = new Promise((resolve) => {
    timer = setTimeout(resolve, SEEN, "unseen")
    off = api.event.on("message.part.updated", ({ properties: { part } }) => {
      if (part.sessionID === own && part.type === "text" && part.text === text) resolve("came")
    })
  })
  try {
    // With the agent and model of the last prompt: without them it would be the default agent, which may do more than plan.
    const { error } = await client.session.promptAsync({
      sessionID: own, agent, model: { providerID: model.providerID, modelID: model.id },
      variant: model.variant === "default" ? undefined : model.variant, parts: [{ type: "text", text }],
    }).catch(() => ({}))
    return error ? "failed" : await seen
  } finally {
    clearTimeout(timer)
    off()
  }
}

// Listen for dev tell, in the folder of dev's herdr-core for sockets, under the number of this process: a line of JSON,
// {session, text}, is answered with what take says.
function listen(api) {
  if (!process.env.HC_SOCKET) return
  const folder = join(dirname(process.env.HC_SOCKET), "run")
  const { uid, mode } = statSync(folder)
  if (uid !== process.getuid() || mode & 0o77) return
  const path = join(folder, `opencode-${process.pid}.sock`)
  rmSync(path, { force: true })
  const server = createServer((conn) => {
    let got = ""
    conn.setEncoding("utf8")
    conn.on("error", () => {})
    conn.on("data", async (more) => {
      const whole = got.includes("\n")
      got += more
      if (whole || !got.includes("\n")) return
      conn.end(await Promise.resolve().then(() => take(api, JSON.parse(got))).catch(() => "failed"))
    })
  })
  server.on("error", () => {})
  server.listen(path, () => chmodSync(path, 0o600))
  api.lifecycle.onDispose(() => {
    server.close()
    rmSync(path, { force: true })
  })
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
    try {
      listen(api)
    } catch {}
  },
}
