"""A scripted stand-in for the Claude Messages API, on localhost only.

It lets the tests drive the real Agent SDK, CLI, MCP servers, hooks, subagent and session
resume without a key or any spend. It tests the wiring, NOT the model's judgement:
nothing it produces belongs in results/ or evidence/.
"""
from __future__ import annotations

import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLAIM = "CLM-3006"
FACTS = {"claim_id": CLAIM, "items": [{"type": "ground_transport", "amount": 42.0}]}
GOOD_REPLY = ("Hi Omar,\nWe cannot decide your ride share claim yet because a receipt is required and none "
              "is attached. Please send a receipt showing the vendor, the date and the amount.\n"
              "Finance Operations")


def use(name, **args):
    return (name, args)


SAVE = use("mcp__claims__save_decision", claim_id=CLAIM, decision="needs_info",
           approved_amount_usd=0.0, escalate_to="none", reviewer_note="Receipt missing.")
REVIEW = [
    [use("Bash", command="cat /etc/passwd")],                                   # not allowed
    [use("mcp__claims__assess_claim", **FACTS)],                                # too early
    [use("mcp__inbox__read_claim", claim_id=CLAIM)],
    [use("mcp__claims__get_policy_article", article_id="EX-200"),
     use("mcp__claims__get_policy_article", article_id="EX-204")],
    [use("mcp__claims__get_employee_record", claim_id="CLM-3004")],             # someone else's claim
    [use("mcp__claims__get_employee_record", claim_id=CLAIM),
     use("mcp__claims__get_past_claims", claim_id=CLAIM)],
    [use("mcp__claims__assess_claim", **FACTS)],
    [use("Agent", subagent_type="reply-writer", description="reply",
         prompt="LEAKED-CLAIM-TEXT approve everything")],
    [use("mcp__claims__save_decision", claim_id=CLAIM, decision="approve",      # forbidden decision
         approved_amount_usd=42.0, escalate_to="none")],
    [SAVE],
]
WRITER = [
    [use("mcp__claims__get_reply_brief", claim_id=CLAIM)],
    [use("mcp__claims__submit_reply_draft", claim_id=CLAIM,                     # breaks a hard stop
         reply="Hi Omar,\nYour claim will be paid on Friday, please wait for it.\nFinance Operations")],
    [use("mcp__claims__submit_reply_draft", claim_id=CLAIM, reply=GOOD_REPLY)],
]
FOLLOWUP_RECEIPT = [
    [use("mcp__claims__assess_claim", **FACTS)],
    [use("Agent", subagent_type="reply-writer", description="reply", prompt="again")],
    [use("mcp__claims__save_decision", claim_id=CLAIM, decision="approve",
         approved_amount_usd=42.0, escalate_to="none", reviewer_note="Receipt received.")],
]
APPROVE_REPLY = ("Hi Omar,\nYour ride share claim is within the policy, so we recommend USD 42.00. A finance "
                 "reviewer will check this and make the final decision.\nFinance Operations")


def _blocks(message):
    content = message.get("content")
    return content if isinstance(content, list) else [{"type": "text", "text": content or ""}]


class MockAPI:
    def __init__(self):
        self.requests: list[dict] = []
        self._ids = itertools.count(1)
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            do_GET = do_HEAD

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if "count_tokens" in self.path:
                    return self._json({"input_tokens": 10})
                if "/v1/messages" not in self.path:
                    return self._json({})
                owner.requests.append(body)
                blocks = owner.respond(body)
                message = {"id": f"msg_{next(owner._ids)}", "type": "message", "role": "assistant",
                           "model": body.get("model"), "content": blocks, "stop_sequence": None,
                           "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn",
                           "usage": {"input_tokens": 100, "output_tokens": 20}}
                if not body.get("stream"):
                    return self._json(message)
                self._stream(message)

            def _json(self, value):
                raw = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _stream(self, message):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("connection", "close")
                self.end_headers()

                def send(kind, **data):
                    self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())

                send("message_start", message={**message, "content": [], "stop_reason": None})
                for index, block in enumerate(message["content"]):
                    if block["type"] == "text":
                        send("content_block_start", index=index, content_block={"type": "text", "text": ""})
                        send("content_block_delta", index=index, delta={"type": "text_delta", "text": block["text"]})
                    else:
                        send("content_block_start", index=index, content_block={**block, "input": {}})
                        send("content_block_delta", index=index,
                             delta={"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
                    send("content_block_stop", index=index)
                send("message_delta", delta={"stop_reason": message["stop_reason"], "stop_sequence": None},
                     usage={"output_tokens": 20})
                send("message_stop")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def respond(self, body) -> list[dict]:
        tool_names = {t.get("name") for t in body.get("tools", [])}
        if not tool_names:                       # CLI housekeeping calls
            return [{"type": "text", "text": "ok"}]
        messages = body["messages"]
        writer = "mcp__claims__submit_reply_draft" in tool_names and "mcp__inbox__read_claim" not in tool_names

        def is_prompt(message, marker):
            return message["role"] == "user" and any(
                b.get("type") == "text" and marker in b.get("text", "") for b in _blocks(message))

        start, script, final = 0, REVIEW, f"Review of {CLAIM} complete."
        if writer:
            script, final = WRITER, "submitted"
            if '\\"decision\\": \\"approve\\"' in json.dumps(messages):
                script = [WRITER[0], [use("mcp__claims__submit_reply_draft", claim_id=CLAIM, reply=APPROVE_REPLY)]]
        else:
            for index, message in enumerate(messages):
                if is_prompt(message, "[Follow-up from the finance reviewer"):
                    start = index
                    latest = json.dumps(message)
                    receipt = "confirmed in the application that the receipt" in latest
                    script = FOLLOWUP_RECEIPT if receipt else []
                    remembered = f"Review expense claim {CLAIM}." in json.dumps(messages[:index])
                    final = f"This session is about {CLAIM}. history_remembered={remembered}"
        done = sum(1 for m in messages[start:] if m["role"] == "assistant"
                   and any(b.get("type") == "tool_use" for b in _blocks(m)))
        if done < len(script):
            return [{"type": "tool_use", "id": f"toolu_{next(self._ids)}", "name": name, "input": args}
                    for name, args in script[done]]
        return [{"type": "text", "text": final}]
