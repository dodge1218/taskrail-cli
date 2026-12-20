"""Generate the three architecture diagrams from ONE specification: Mermaid source (.mmd, editable) and SVG (rendered by this script).
PNG exports are made from the SVGs with a headless browser (see docs/diagrams/README.md). Run: python docs/diagrams/build.py

Status vocabulary (kept identical in every diagram):
  V verified    - implemented and independently verified (tests, CI, or a recorded end-to-end run)
  I implemented - code exists but is not independently verified for this use
  P planned     - planned or experimental; NOT implemented as described
  O optional    - optional, separately authorized capacity; not provisioned
  X external    - third-party software we integrate with, not ours
No credentials, addresses, host aliases or account names appear here by design.
"""
import html, pathlib

OUT = pathlib.Path(__file__).resolve().parent
STYLE = {  # fill, stroke, dash, text
    "V": ("#d8f3dc", "#2d6a4f", "", "#1b4332"),
    "I": ("#dbe9f9", "#1d4e89", "", "#12355e"),
    "P": ("#fff1cc", "#b7791f", "6 4", "#6b4a0b"),
    "O": ("#eeeeee", "#6b7280", "2 4", "#374151"),
    "X": ("#ffffff", "#374151", "", "#111827"),
}
LEGEND = [("V", "Implemented and independently verified"), ("I", "Implemented, not yet verified"), ("P", "Planned or experimental"),
          ("O", "Optional, separately authorized capacity"), ("X", "External software (not ours)")]


def esc(s):
    return html.escape(s, quote=True)


class Diagram:
    def __init__(self, name, title, width=1180):
        self.name, self.title, self.w = name, title, width
        self.rows = []      # (label, [ (id, title, sub, status) ])
        self.edges = []     # (from, to, text, style)
        self.notes = []

    def row(self, label, boxes):
        self.rows.append((label, boxes))
        return self

    def edge(self, a, b, text="", dotted=False):
        self.edges.append((a, b, text, dotted))
        return self

    # ------------------------------------------------------------------ mermaid
    def mermaid(self):
        L = ["flowchart TB"]
        for i, (label, boxes) in enumerate(self.rows):
            L.append(f'  subgraph r{i}["{label}"]')
            L.append("    direction LR")
            for bid, t, sub, st in boxes:
                text = t + ("<br/>" + sub if sub else "")
                L.append(f'    {bid}["{text}"]:::{st}')
            L.append("  end")
        for a, b, t, dotted in self.edges:
            arrow = "-.->" if dotted else "-->"
            L.append(f'  {a} {arrow}{"|" + t + "|" if t else ""} {b}')
        L += ["  classDef V fill:#d8f3dc,stroke:#2d6a4f,color:#1b4332",
              "  classDef I fill:#dbe9f9,stroke:#1d4e89,color:#12355e",
              "  classDef P fill:#fff1cc,stroke:#b7791f,color:#6b4a0b,stroke-dasharray: 6 4",
              "  classDef O fill:#eeeeee,stroke:#6b7280,color:#374151,stroke-dasharray: 2 4",
              "  classDef X fill:#ffffff,stroke:#374151,color:#111827"]
        return "\n".join(L) + "\n"

    # ------------------------------------------------------------------ svg
    def svg(self):
        pad, lab_w, gap, row_gap = 24, 150, 14, 34
        top = 64
        pos, y = {}, top
        parts = []
        for label, boxes in self.rows:
            n = len(boxes)
            bw = (self.w - 2 * pad - lab_w - gap * (n - 1)) / n
            h = 62 if all(not b[2] for b in boxes) else 78
            parts.append(f'<text x="{pad}" y="{y + h / 2 + 4}" class="rowlab">{esc(label)}</text>')
            for i, (bid, t, sub, st) in enumerate(boxes):
                x = pad + lab_w + i * (bw + gap)
                f, s, d, tc = STYLE[st]
                da = f' stroke-dasharray="{d}"' if d else ""
                parts.append(f'<rect x="{x:.0f}" y="{y}" width="{bw:.0f}" height="{h}" rx="9" fill="{f}" stroke="{s}" stroke-width="1.8"{da}/>')
                parts.append(f'<text x="{x + bw / 2:.0f}" y="{y + 25}" text-anchor="middle" class="bt" fill="{tc}">{esc(t)}</text>')
                if sub:
                    for k, line in enumerate(sub.split("|")):
                        parts.append(f'<text x="{x + bw / 2:.0f}" y="{y + 44 + 15 * k}" text-anchor="middle" class="bs" fill="{tc}">{esc(line)}</text>')
                pos[bid] = (x + bw / 2, y, y + h)
            y += h + row_gap
        # connectors: draw as thin vertical lines from source bottom to target top where both exist
        for a, b, t, dotted in self.edges:
            if a not in pos or b not in pos:
                continue
            ax, ay0, ay1 = pos[a]
            bx, by0, by1 = pos[b]
            da = ' stroke-dasharray="5 4"' if dotted else ""
            if by0 > ay1:
                parts.insert(0, f'<path d="M{ax:.0f} {ay1} L{ax:.0f} {ay1 + 12} L{bx:.0f} {by0 - 12} L{bx:.0f} {by0}" fill="none" stroke="#6b7280" stroke-width="1.4"{da} marker-end="url(#ah)"/>')
            else:  # feedback (upwards): route down the right margin
                xr = self.w - 14
                parts.insert(0, f'<path d="M{ax:.0f} {ay1} L{ax:.0f} {ay1 + 10} L{xr} {ay1 + 10} L{xr} {by0 - 10} L{bx:.0f} {by0 - 10} L{bx:.0f} {by0}" fill="none" stroke="#b7791f" stroke-width="1.6"{da} marker-end="url(#ah2)"/>')
                if t:
                    parts.append(f'<text x="{xr - 8}" y="{ay1 + 28}" text-anchor="end" class="fb">{esc(t)}</text>')
        ly = y + 6
        parts.append(f'<text x="{pad}" y="{ly + 14}" class="rowlab">Legend</text>')
        lx = pad + lab_w
        for st, text in LEGEND:
            if lx + 28 + 7.0 * len(text) > self.w - 20:
                lx, ly = pad + lab_w, ly + 24
            f, s, d, tc = STYLE[st]
            da = f' stroke-dasharray="{d}"' if d else ""
            parts.append(f'<rect x="{lx}" y="{ly}" width="22" height="16" rx="4" fill="{f}" stroke="{s}" stroke-width="1.6"{da}/>')
            parts.append(f'<text x="{lx + 28}" y="{ly + 13}" class="lg">{esc(text)}</text>')
            lx += 28 + 7.0 * len(text) + 16
        foot = ly + 44
        for k, n in enumerate(self.notes):
            parts.append(f'<text x="{pad}" y="{foot + 17 * k}" class="note">{esc(n)}</text>')
        H = foot + 17 * len(self.notes) + 10
        css = ("text{font-family:Segoe UI,Helvetica,Arial,sans-serif}.bt{font-size:14px;font-weight:600}.bs{font-size:11.5px}.rowlab{font-size:12px;font-weight:600;fill:#4b5563}"
               ".lg{font-size:11.5px;fill:#374151}.note{font-size:11.5px;fill:#4b5563}.fb{font-size:11px;fill:#8a5a00;font-style:italic}.title{font-size:19px;font-weight:700;fill:#111827}")
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {H:.0f}" width="{self.w}" height="{H:.0f}" role="img" aria-label="{esc(self.title)}">'
                f'<style>{css}</style><rect width="100%" height="100%" fill="#ffffff"/>'
                '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="#6b7280"/></marker>'
                '<marker id="ah2" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="#b7791f"/></marker></defs>'
                f'<text x="{pad}" y="34" class="title">{esc(self.title)}</text>')
        return head + "".join(parts) + "</svg>\n"

    def write(self):
        (OUT / f"{self.name}.mmd").write_text(self.mermaid(), encoding="utf-8", newline="\n")
        (OUT / f"{self.name}.svg").write_text(self.svg(), encoding="utf-8", newline="\n")


PRINCIPLE = "Principle: maximize verified useful work by combining prepaid inference capacity, context efficiency, resource allocation and optional temporary compute."


def overview():
    d = Diagram("01-system-overview", "TaskRail system overview: what exists and what is planned")
    d.row("You", [("user", "Developer / chat / scheduled jobs", "", "X")])
    d.row("Agent runtime", [("oc", "OpenClaw", "persistent agent runtime (model loop, memory, plugins)", "X")])
    d.row("Layers added to it", [
        ("cc", "ContextClaw", "context efficiency, compaction|plugin exists; adaptive policy planned", "I"),
        ("tr", "TaskRail", "specs, budgets, acceptance checks,|proof receipts, recovery, approval gates", "V"),
        ("os", "OpenShell", "permission enforcement|not investigated or demonstrated", "P")])
    d.row("Eligibility gate", [("ma", "Model-assurance registry", "which models may get which workloads and permissions (separate project; interface planned)", "P")])
    d.row("Capacity", [
        ("cap1", "Prepaid and free", "free API keys, Codex, Claude, Gemini subscriptions|(routing implemented; Codex lane demonstrated)", "V"),
        ("cap2", "Local inference", "own machines, OpenAI-compatible servers|(planned; mock endpoints first)", "P"),
        ("cap3", "Temporary augmentation", "rented GPU endpoints, metered APIs|(optional; nothing provisioned)", "O")])
    d.row("Work", [("w1", "Software", "", "X"), ("w2", "Authorized security research", "", "X"), ("w3", "Scientific computing", "", "X"), ("w4", "Admin / business", "", "X")])
    d.row("Evidence", [("pl", "Proof Lab and resource accounting", "verified outcomes, tokens and allowance, actual marginal cash, human time, reproducible benchmarks", "V")])
    for a, b in [("user", "oc"), ("oc", "cc"), ("oc", "tr"), ("oc", "os"), ("tr", "ma"), ("ma", "cap1"), ("tr", "cap1"), ("cap1", "w1"), ("w1", "pl")]:
        d.edge(a, b)
    d.edge("pl", "tr", "feedback: allocation and context policy (planned)", dotted=True)
    d.notes = [PRINCIPLE, "Rows describe relationships, not mandatory serial execution. TaskRail does not control OpenClaw's internal model loop."]
    return d


def technical():
    d = Diagram("02-technical-architecture", "Technical architecture: decisions, boundaries and telemetry", width=1280)
    d.row("Entry", [("cli", "CLI", "taskrail ...", "V"), ("mcp", "MCP server", "taskrail_* tools (no approve)", "V"), ("ocsh", "OpenClaw agent shell", "runs the CLI (demonstrated once)", "V"),
                    ("ocmcp", "OpenClaw MCP tool path", "registration accepted; tool calls not demonstrated", "P")])
    d.row("Task rails", [("spec", "Task spec + budget", "objective, limits, check command", "V"), ("ctx", "Context pack", "bounded files; experimental bounded nodes", "I"),
                         ("rec", "Recovery", "interrupted-run detection, timeouts, caps", "V"), ("gate", "Approval gate", "human records approval; agent cannot", "V")])
    d.row("Routing (opt-in)", [("pol", "Policy", "lane order, caps, reset windows,|never silent paid fallback", "V"), ("rt", "Router", "reserve, call, settle spend", "V"),
                                                                       ("elig", "Model eligibility check", "assurance registry (planned)", "P"), ("q", "Queue / defer when exhausted", "", "I")])
    d.row("Lanes", [("l1", "Free key", "", "V"), ("l2", "Subscription CLI", "Codex (demonstrated), Claude, Gemini", "V"), ("l3", "Metered API", "off unless authorized", "O"),
                    ("l4", "Local / custom endpoint", "OpenAI-compatible; mock first", "P"), ("l5", "Remote GPU (ephemeral)", "lifecycle simulated only", "O")])
    d.row("Verification", [("chk", "Acceptance check", "run by TaskRail, not the worker", "V"), ("ind", "Independent re-run", "completion receipt (example)", "V"),
                           ("proof", "Proof packet", "hashes, exit codes, evidence labels", "V")])
    d.row("Security boundary", [("sec", "TaskRail is not a sandbox", "OS-level permission enforcement belongs to OpenShell or the OS", "V"), ("osb", "OpenShell policy, positive and negative controls", "not yet demonstrated", "P")])
    d.row("Telemetry", [("led", "Resource ledger", "metered, subscription, free, local|each value: observed, estimated or unavailable", "V"), ("ccl", "ContextClaw receipts", "read-only ingest (unit-tested, dry run)", "I"),
                        ("bench", "Proof Lab", "schema, paired statistics, CI-checked submissions", "V")])
    d.row("Context lifecycle", [("cl", "ContextClaw in OpenClaw's context-engine slot", "assemble / compact policy; adaptive vs aggressive comparison planned", "P")])
    for a, b in [("cli", "spec"), ("mcp", "spec"), ("spec", "pol"), ("pol", "l1"), ("rt", "l2"), ("l2", "chk"), ("chk", "proof"), ("proof", "led"), ("ocsh", "ctx")]:
        d.edge(a, b)
    d.edge("bench", "pol", "feedback to policy (planned)", dotted=True)
    d.notes = ["One decision-maker per operation: OpenClaw chooses its own model for its own loop; TaskRail chooses the lane for work delegated through TaskRail. No second budget ledger.", PRINCIPLE]
    return d


def deployment():
    d = Diagram("03-deployment-topology", "Deployment topology (generic; no addresses or machine names)")
    d.row("Your machines", [("ws", "Developer workstation", "TaskRail CLI and MCP,|resource ledger, Proof Lab", "V"), ("host", "Always-on Linux host", "OpenClaw gateway + agent, ContextClaw,|TaskRail (demonstrated here once)", "V"),
                            ("other", "Other local machines", "optional inference servers|(planned)", "P")])
    d.row("Private link", [("net", "Private network or authenticated tunnel", "outbound only; no inbound ports; key-based auth", "P")])
    d.row("Prepaid providers", [("p1", "Codex (ChatGPT login)", "official CLI; demonstrated", "V"), ("p2", "Claude / Gemini subscriptions", "official CLIs; not demonstrated here", "I"), ("p3", "Free API keys", "capped, never for private data", "V")])
    d.row("Optional capacity", [("g1", "Rented GPU endpoint", "connect, validate, run, export receipts, terminate|NOT provisioned; lifecycle simulated only", "O"), ("g2", "Metered API", "disabled by default", "O")])
    d.row("Where work runs", [("pl1", "Low-risk, deterministic tasks", "free and prepaid lanes first", "V"), ("pl2", "Private or sensitive data", "never to free keys; local or approved lanes only", "V"),
                              ("pl3", "Heavy or specialist models", "only after eligibility check and explicit authorization", "P")])
    for a, b in [("ws", "net"), ("host", "net"), ("other", "net"), ("net", "p1"), ("net", "g1")]:
        d.edge(a, b)
    d.notes = ["The model-assurance registry gates which models receive which workloads and permissions (planned interface).", PRINCIPLE]
    return d


if __name__ == "__main__":
    for f in (overview, technical, deployment):
        f().write()
    print("wrote", ", ".join(sorted(p.name for p in OUT.glob("0*"))))
