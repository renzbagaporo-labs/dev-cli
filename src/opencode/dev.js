// Has an OpenCode that dev started say what it does, as Claude Code, Codex and Antigravity do by themselves: idle, working, or
// blocked, waiting for you, in the terminal's own language for that (OSC 7501); and which session is on its screen, which
// nothing else tells. And has it take what dev agent tell sends, by a socket that only you can open. dev names tui.json, beside this,
// in OPENCODE_TUI_CONFIG for that one run; no settings are changed.

import { chmodSync, readdirSync, rmSync, statSync } from "node:fs"
import { createServer } from "node:net"
import { dirname, join } from "node:path"

const EVERY = 200 // ms; reading what OpenCode has in memory.
const SEEN = 5000 // ms OpenCode has to put a message in the session.
const LINE = 5000 // ms dev agent tell has to send its line.
const MOST = 1 << 18 // Characters of that line; the longest message has 20,000, and the paths of its files.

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

// What the promise gives, or instead where that takes ms or fails.
const within = (ms, promise, instead) =>
  new Promise((resolve) => {
    const timer = setTimeout(resolve, ms, instead)
    timer.unref?.()
    promise.then(resolve, () => resolve(instead)).then(() => clearTimeout(timer))
  })

// Put the text in the session as a prompt of its own, the draft left alone, and say what became of it: "came", "unseen" when
// nothing tells, or why it was not sent. OpenCode reads it at once, or at the next step of the turn at work.
async function take(api, { session, text }) {
  const { client, state } = api
  // Only what says whom it is from, so that nothing passes for what you typed.
  if (typeof text !== "string" || !text.startsWith("Message from ")) return "unsigned"
  const lists = await within(SEEN, Promise.all([client.permission.list(), client.question.list()]), [])
  const asked = lists.map((list) => list?.data)
  // What follows rests on these; an OpenCode that has them otherwise is one dev does not know.
  const known = asked.length === 2 && asked.every((all) => Array.isArray(all) && all.every((one) => typeof one?.sessionID === "string"))
  if (!known || typeof client.session.promptAsync !== "function" || typeof api.event.on !== "function") return "unfamiliar"
  const own = shown(api) && first(api, shown(api))
  if (!own || own !== session) return "another"
  // Also of a subagent. Should you refuse what is asked, the turn ends and what came meanwhile is not read.
  if (asked.flat().some(({ sessionID }) => first(api, sessionID) === own)) return "blocked"
  const { agent, model, revert } = state.session.get(own)
  if (revert) return "undone" // OpenCode deletes what you undid at the next prompt, and /redo is no more.
  if (!agent || !model) return "unknown"
  if (![agent, model.providerID, model.id].every((word) => typeof word === "string")) return "unfamiliar"
  let off
  const seen = new Promise((resolve) => {
    off = api.event.on("message.part.updated", (event) => {
      const part = event?.properties?.part
      if (part?.sessionID === own && part.type === "text" && part.text === text) resolve("came")
    })
  })
  // From here on only a refusal of OpenCode's own says that it did not come.
  try {
    // With the agent and model of the last prompt: without them it would be the default agent, which may do more than plan.
    const sending = client.session.promptAsync({
      sessionID: own, agent, model: { providerID: model.providerID, modelID: model.id },
      variant: model.variant === "default" ? undefined : model.variant, parts: [{ type: "text", text }],
    })
    const refused = async () => {
      const said = await sending
      return said?.error && said.response?.status >= 400 && said.response.status < 500 ? "failed" : seen
    }
    return await within(SEEN, Promise.race([seen, refused()]), "unseen")
  } catch {
    return "unseen"
  } finally {
    try {
      off()
    } catch {}
  }
}

// Listen for dev agent tell, in the folder of dev's herdr-core for sockets, under the number of this process: a line of JSON,
// {session, text}, is answered with what take says, one after the other.
function listen(api) {
  if (!process.env.HC_SOCKET) return
  const folder = join(dirname(process.env.HC_SOCKET), "run")
  const { uid, mode } = statSync(folder)
  if (uid !== process.getuid() || mode & 0o77) return
  for (const name of readdirSync(folder)) {
    const pid = Number(/^opencode-(\d+)\.sock$/.exec(name)?.[1])
    try {
      if (pid && pid !== process.pid) process.kill(pid, 0)
    } catch (error) {
      if (error.code === "ESRCH") rmSync(join(folder, name), { force: true }) // Of one that was killed.
    }
  }
  const path = join(folder, `opencode-${process.pid}.sock`)
  rmSync(path, { force: true })
  const open = new Set()
  let last = Promise.resolve()
  const server = createServer((conn) => {
    open.add(conn)
    conn.unref()
    const late = setTimeout(() => conn.destroy(), LINE)
    late.unref?.()
    let got = ""
    conn.setEncoding("utf8")
    conn.on("error", () => {})
    conn.on("close", () => {
      clearTimeout(late)
      open.delete(conn)
    })
    const read = (more) => {
      got += more
      const end = got.indexOf("\n")
      if (end < 0 && got.length <= MOST) return
      conn.off("data", read)
      conn.resume() // What follows is read and dropped.
      clearTimeout(late)
      if (end < 0 || end > MOST) return conn.end("failed")
      last = last.then(async () => {
        if (!open.has(conn)) return // dev agent tell has gone, and has said that it may have arrived.
        let said = "unfamiliar" // take throws only before it sends.
        try {
          said = await take(api, JSON.parse(got.slice(0, end)))
        } catch {}
        conn.end(said)
      }).catch(() => {})
    }
    conn.on("data", read)
  })
  server.on("error", () => {})
  server.listen(path, () => {
    try {
      chmodSync(path, 0o600)
    } catch {}
  })
  server.unref()
  api.lifecycle.onDispose(() => {
    try {
      server.close()
      for (const conn of open) conn.destroy()
      rmSync(path, { force: true })
    } catch {}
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
