// TaskRail per-turn context engine (experimental). No inference, no dependencies.
// Decision rule per assemble(): fold old tool results larger than foldMinChars into a digest that names an archive file,
// but only when the total saving is at least minSavingChars (a rewrite invalidates the cached prefix once; small savings
// are not worth it). Folds are recorded per session and replayed byte-identically, so the new prefix stays cacheable.
// The first user message (task contract, rules, acceptance) and the last keepRecent messages are never changed.
import { createHash } from "node:crypto";
import { appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const textOf = (m) => typeof m.content === "string" ? m.content
  : Array.isArray(m.content) ? m.content.map((p) => (typeof p === "string" ? p : p.text || "")).join("") : "";
const isTool = (m) => ["tool", "toolResult", "tool_result"].includes(m.role) || m.type === "tool_result";

export default function register(api) {
  const cfg = { foldMinChars: 1500, minSavingChars: 6000, keepRecentTurns: 1, ...(api.pluginConfig || {}) };
  api.registerContextEngine("taskrail-ctx", (ctx) => {
    const dir = join(ctx?.agentDir || "/tmp", "taskrail-ctx");
    mkdirSync(join(dir, "archive"), { recursive: true });
    const folded = new Map(); // sessionId -> Map(sha -> digest)
    const committed = new Set();
    const log = (rec) => appendFileSync(join(dir, "decisions.jsonl"), JSON.stringify({ ts: Date.now(), ...rec }) + "\n");
    return {
      info: { id: "taskrail-ctx", name: "TaskRail per-turn context", version: "0.1.0", ownsCompaction: false,
        transcriptSemantics: { currentTurnFence: "before-current-turn-entry-v1", turnAdvancementIdempotency: "atomic-idempotent-v1" } },
      async commitTurn({ advancementKey }) {
        // TaskRail keeps no transcript of its own (the host store stays authoritative); record the key once.
        if (committed.has(advancementKey)) return { status: "duplicate" };
        committed.add(advancementKey);
        appendFileSync(join(dir, "commits.jsonl"), JSON.stringify({ ts: Date.now(), advancementKey }) + "\n");
        return { status: "committed" };
      },
      async ingest() { return { ingested: true }; },
      async assemble({ sessionId, messages }) {
        const msgs = messages || [];
        const firstUser = msgs.findIndex((m) => m.role === "user");
        // protect the most recent keepRecentTurns turns (from that user message on); older turns are eligible
        const userIdx = msgs.map((m, i) => (m.role === "user" ? i : -1)).filter((i) => i >= 0);
        const protectFrom = userIdx.length >= cfg.keepRecentTurns ? userIdx[userIdx.length - cfg.keepRecentTurns] : 0;
        const done = folded.get(sessionId) || new Map();
        const cand = [];
        msgs.forEach((m, i) => {
          if (i === firstUser || i >= protectFrom || !isTool(m)) return;
          const t = textOf(m);
          if (t.length >= cfg.foldMinChars) cand.push([i, t]);
        });
        const saving = cand.reduce((s, [, t]) => s + t.length, 0);
        const fold = done.size > 0 || saving >= cfg.minSavingChars;
        let outChars = 0;
        const out = msgs.map((m, i) => {
          const hit = fold && cand.find(([j]) => j === i);
          if (!hit) { outChars += textOf(m).length; return m; }
          const t = hit[1], sha = createHash("sha256").update(t).digest("hex").slice(0, 16);
          if (!done.has(sha)) {
            writeFileSync(join(dir, "archive", sha + ".txt"), t);
            const lines = t.split("\n");
            done.set(sha, `[taskrail-ctx: tool output archived (${t.length} chars, ${lines.length} lines, sha ${sha}). ` +
              `First line: ${lines[0].slice(0, 160)} | Last lines: ${lines.slice(-3).join(" / ").slice(0, 300)}. ` +
              `Re-run the command or read the file again if the full output is needed.]`);
          }
          outChars += done.get(sha).length;
          return { ...m, content: typeof m.content === "string" ? done.get(sha) : [{ type: "text", text: done.get(sha) }] };
        });
        folded.set(sessionId, done);
        const inChars = msgs.reduce((s, m) => s + textOf(m).length, 0);
        log({ sessionId, roles: msgs.map((m) => (m.role || m.type) + ":" + textOf(m).length + ":" + (Array.isArray(m.content) ? m.content.map((p) => p.type).join("|") : typeof m.content)).slice(0, 12), inMsgs: msgs.length, inChars, outChars, candidates: cand.length, saving, folded: fold ? cand.length : 0 });
        return { messages: out, estimatedTokens: Math.ceil(outChars / 4) };
      },
      async compact() { return { ok: true, compacted: false, reason: "taskrail-ctx does not own compaction" }; },
    };
  });
}
