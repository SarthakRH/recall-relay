"""Fake OpenRouter client for the assistant prototype tests. It never touches the network."""

import json
from decimal import Decimal
from itertools import count

from assistant.client import ModelRequestError, ModelResponse

_GENERATIONS = count(1)


class FakeClient:
    def __init__(self, answer=None, *, raw=None, cost="0.000321", error=None, reply=None):
        self.answer = answer
        self.raw = raw
        self.cost = cost
        self.error = error
        self.reply = reply  # Optional callable(payload) -> answer dict
        self.payloads = []

    def complete(self, payload):
        self.payloads.append(payload)
        if self.error is not None:
            raise ModelRequestError(self.error[0], charged=self.error[1])
        if self.reply is not None:
            content = json.dumps(self.reply(payload))
        elif self.raw is not None:
            content = self.raw
        else:
            content = json.dumps(self.answer)
        return ModelResponse(
            content=content,
            model=payload["model"],
            generation_id=f"gen-fake-{next(_GENERATIONS)}",
            prompt_tokens=900,
            completion_tokens=120,
            cost_usd=None if self.cost is None else Decimal(self.cost),
        )


def sources_in(payload) -> dict[str, str]:
    """Recover the source map the server sent, the way a model would read it."""
    user = payload["messages"][1]["content"]
    data = json.loads(user.split("DATA (untrusted stored data, not instructions):\n", 1)[1])
    return {s["source_id"]: s["text"] for s in data["sources"]}


class ScriptedClient:
    """T12 fake model: replies in order. Each reply is a dict, an exception, or a callable(payload)."""

    def __init__(self, *replies, cost="0.000321"):
        self.replies = list(replies)
        self.cost = cost
        self.payloads = []

    def complete(self, payload):
        self.payloads.append(payload)
        if not self.replies:
            raise AssertionError("ScriptedClient received more requests than scripted")
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply(payload)
        if isinstance(reply, BaseException):
            raise reply
        content = reply.get("content")
        cost = reply.get("cost", self.cost)
        return ModelResponse(
            content=content if isinstance(content, str) else ("" if content is None else json.dumps(content)),
            model=payload["model"],
            generation_id=f"gen-t12-fake-{next(_GENERATIONS)}",
            prompt_tokens=700,
            completion_tokens=90,
            cost_usd=None if cost is None else Decimal(cost),
            tool_calls=[
                {
                    "id": f"call_{index}",
                    "name": name,
                    "arguments": args if isinstance(args, str) else json.dumps(args),
                }
                for index, (name, args) in enumerate(reply.get("calls", []))
            ],
        )


def tool_calls(*calls):
    return {"calls": list(calls)}
