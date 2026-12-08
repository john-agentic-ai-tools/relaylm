"""Bedrock Converse <-> OpenAI chat completions, for the local model.

Text, tool use and structured output are translated. Media is refused;
settings the local model can't honour (guardrails, cache points, model
extras) are dropped and reported, so the call log can show them.
"""

import json
from dataclasses import dataclass
from typing import Any

from relaylm.cloud.errors import validation

LOCAL_MODEL = "local"
_MEDIA = ("image", "document", "video")
_IGNORED_TOP = (
    "guardrailConfig",
    "additionalModelRequestFields",
    "promptVariables",
    "performanceConfig",
)
_STOP = {"length": "max_tokens", "content_filter": "content_filtered"}


@dataclass(frozen=True)
class Reply:
    body: dict[str, Any]
    schema_miss: bool  # structured output that isn't JSON


def _texts(
    blocks: list[dict[str, Any]], where: str, ignored: list[str], sep: str = "\n"
) -> str:
    texts = []
    for block in blocks:
        if "text" in block:
            texts.append(block["text"])
        elif "json" in block:
            texts.append(json.dumps(block["json"]))
        elif media := next((m for m in _MEDIA if m in block), None):
            raise validation(
                f"{media} content is not supported by the RelayLM local stack."
            )
        else:
            ignored.append(f"{where}.{next(iter(block), 'unknown')}")
    return sep.join(texts)


def _messages(body: dict[str, Any], ignored: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system := _texts(body.get("system", []), "system", ignored, "\n\n"):
        out.append({"role": "system", "content": system})
    for msg in body.get("messages", []):
        text_blocks: list[dict[str, Any]] = []
        calls = []
        for block in msg.get("content", []):
            if use := block.get("toolUse"):
                calls.append(
                    {
                        "id": use["toolUseId"],
                        "type": "function",
                        "function": {
                            "name": use["name"],
                            "arguments": json.dumps(use.get("input", {})),
                        },
                    }
                )
            elif result := block.get("toolResult"):
                content = _texts(result.get("content", []), "toolResult", ignored)
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": result["toolUseId"],
                        "content": content,
                    }
                )
            elif "reasoningContent" in block:
                continue  # earlier thinking: the local model doesn't need it back
            else:
                text_blocks.append(block)
        text = _texts(text_blocks, "messages", ignored)
        if calls:
            out.append(
                {"role": "assistant", "content": text or None, "tool_calls": calls}
            )
        elif text or not out or msg["role"] == "assistant":
            out.append({"role": msg["role"], "content": text})
    if not any(m["role"] in ("user", "tool") for m in out):
        raise validation("messages must contain at least one user message.")
    return out


def _tools(config: dict[str, Any], ignored: list[str]) -> dict[str, Any]:
    tools = []
    for tool in config.get("tools", []):
        if spec := tool.get("toolSpec"):
            function = {"name": spec["name"], "parameters": spec["inputSchema"]["json"]}
            if spec.get("description"):
                function["description"] = spec["description"]
            tools.append({"type": "function", "function": function})
        else:
            ignored.append(f"toolConfig.{next(iter(tool), 'unknown')}")
    out: dict[str, Any] = {"tools": tools}
    choice = config.get("toolChoice", {})
    if named := choice.get("tool"):
        out["tool_choice"] = {"type": "function", "function": {"name": named["name"]}}
    elif "any" in choice:
        out["tool_choice"] = "required"
    elif "auto" in choice:
        out["tool_choice"] = "auto"
    return out


def to_openai(body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """A chat-completions request for the local model, and what was dropped."""
    ignored: list[str] = []
    req: dict[str, Any] = {"model": LOCAL_MODEL, "messages": _messages(body, ignored)}
    cfg = body.get("inferenceConfig", {})
    for src, dst in (
        ("maxTokens", "max_tokens"),
        ("temperature", "temperature"),
        ("topP", "top_p"),
        ("stopSequences", "stop"),
    ):
        if src in cfg:
            req[dst] = cfg[src]
    if tool_config := body.get("toolConfig"):
        req.update(_tools(tool_config, ignored))
    fmt = body.get("outputConfig", {}).get("textFormat", {})
    if fmt.get("type") == "json_schema":
        spec = fmt.get("structure", {}).get("jsonSchema", {})
        schema = spec.get("schema", {})
        try:
            schema = json.loads(schema) if isinstance(schema, str) else schema
        except ValueError as exc:
            raise validation(
                "outputConfig jsonSchema.schema is not valid JSON."
            ) from exc
        req["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": spec.get("name") or "output",
                "schema": schema,
                "strict": True,
            },
        }
    ignored.extend(k for k in _IGNORED_TOP if k in body)
    return req, ignored


def from_openai(
    completion: dict[str, Any], latency_ms: int, structured: bool = False
) -> Reply:
    """The Converse response for a chat completion."""
    choice = completion["choices"][0]
    message = choice.get("message") or {}
    content: list[dict[str, Any]] = []
    miss = False
    if reasoning := message.get("reasoning_content"):
        content.append({"reasoningContent": {"reasoningText": {"text": reasoning}}})
    if text := message.get("content"):
        content.append({"text": text})
        if structured:
            try:
                json.loads(text)
            except ValueError:
                miss = True
    calls = message.get("tool_calls") or []
    for call in calls:
        try:
            args = json.loads(call["function"].get("arguments") or "{}")
        except ValueError:
            args, miss = {}, True  # Converse needs an object; the app's check fails
        content.append(
            {
                "toolUse": {
                    "toolUseId": call["id"],
                    "name": call["function"]["name"],
                    "input": args,
                }
            }
        )
    finish = choice.get("finish_reason")
    if calls:
        stop = "tool_use"  # vLLM may say "stop" after a named tool choice
    elif finish == "stop" and isinstance(choice.get("stop_reason"), str):
        stop = "stop_sequence"  # vLLM names the stop string it hit
    else:
        stop = _STOP.get(finish or "", "end_turn")
    usage = completion.get("usage") or {}
    inp, out = (
        int(usage.get("prompt_tokens", 0)),
        int(usage.get("completion_tokens", 0)),
    )
    return Reply(
        {
            "output": {"message": {"role": "assistant", "content": content}},
            "stopReason": stop,
            "usage": {
                "inputTokens": inp,
                "outputTokens": out,
                "totalTokens": inp + out,
            },
            "metrics": {"latencyMs": latency_ms},
        },
        miss,
    )
