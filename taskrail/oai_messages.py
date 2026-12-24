"""Messages-shape <-> OpenAI Responses-shape adapter. Standard library only.

The context architectures in taskrail/bounded.py (long, compact, bounded, incremental) build Anthropic Messages-style
conversations: a list of {"role", "content"} where content is a string or a list of blocks (text, tool_use, tool_result).
This module lets the same code drive an OpenAI account: the conversation is translated to Responses API input items for
each call (stateless: no previous_response_id, so what the model sees is exactly what the architecture assembled), and
the response is translated back into a Messages-shaped dict with "content" blocks and a "stop_reason".

Both arms of a comparison therefore share one code path; only the context architecture differs.
"""
from __future__ import annotations

import json


def to_input(system_text, msgs):
    items = [{"role": "developer", "content": system_text}] if system_text else []
    for m in msgs:
        c = m.get("content")
        if isinstance(c, str):
            items.append({"role": m["role"], "content": c})
            continue
        for b in c or []:
            t = b.get("type")
            if t == "text":
                if b.get("text"):
                    items.append({"role": m["role"], "content": b["text"]})
            elif t == "tool_use":
                items.append({"type": "function_call", "call_id": b["id"], "name": b["name"],
                              "arguments": json.dumps(b.get("input") or {})})
            elif t == "tool_result":
                out = b.get("content")
                if not isinstance(out, str):
                    out = "".join(x.get("text", "") for x in out or [] if isinstance(x, dict))
                items.append({"type": "function_call_output", "call_id": b["tool_use_id"], "output": out})
            # thinking / reasoning blocks are not replayed: Responses reasoning items are model-private here
    return items


def from_response(d):
    """Responses API result -> {"content": [blocks], "stop_reason": ...} (Messages shape)."""
    content = []
    for o in d.get("output", []):
        if o.get("type") == "message":
            txt = "".join(c.get("text", "") for c in o.get("content", []) if c.get("type") in ("output_text", "text"))
            if txt:
                content.append({"type": "text", "text": txt})
        elif o.get("type") == "function_call":
            try:
                inp = json.loads(o.get("arguments") or "{}")
                trunc = False
            except ValueError:
                inp, trunc = {}, True
            content.append({"type": "tool_use", "id": o.get("call_id"), "name": o.get("name"), "input": inp,
                            **({"_truncated": True} if trunc else {})})
    reason = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    inc = (d.get("incomplete_details") or {}).get("reason")
    if d.get("status") == "incomplete" and inc == "max_output_tokens":
        reason = "max_tokens"
    elif inc == "content_filter":
        reason = "refusal"
    return {"id": d.get("id"), "content": content, "stop_reason": reason, "usage": d.get("usage", {})}
