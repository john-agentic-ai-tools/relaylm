import json

import pytest

from relaylm.cloud import converse
from relaylm.cloud.errors import BedrockError

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}


def _request(**extra: object) -> dict:
    return {
        "system": [{"text": "Be brief."}, {"text": "Reply in JSON."}],
        "messages": [{"role": "user", "content": [{"text": "Say ok"}]}],
        "inferenceConfig": {"maxTokens": 300},
        **extra,
    }


def _completion(message: dict, finish: str = "stop", **choice: object) -> dict:
    return {
        "choices": [
            {"index": 0, "message": message, "finish_reason": finish, **choice}
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
    }


class TestRequest:
    def test_system_messages_and_inference_config(self) -> None:
        body = _request(
            inferenceConfig={
                "maxTokens": 300,
                "temperature": 0.2,
                "topP": 0.9,
                "stopSequences": ["END"],
            }
        )
        req, ignored = converse.to_openai(body)
        assert req["model"] == "local"
        assert req["messages"] == [
            {"role": "system", "content": "Be brief.\n\nReply in JSON."},
            {"role": "user", "content": "Say ok"},
        ]
        assert req["max_tokens"] == 300
        assert req["temperature"] == 0.2
        assert req["top_p"] == 0.9
        assert req["stop"] == ["END"]
        assert ignored == []

    def test_json_schema_output_is_constrained(self) -> None:
        # d3-forge-evaluate sends the schema as a JSON string.
        fmt = {
            "textFormat": {
                "type": "json_schema",
                "structure": {
                    "jsonSchema": {"name": "case", "schema": json.dumps(SCHEMA)}
                },
            }
        }
        req, _ = converse.to_openai(_request(outputConfig=fmt))
        assert req["response_format"] == {
            "type": "json_schema",
            "json_schema": {"name": "case", "schema": SCHEMA, "strict": True},
        }

    def test_forced_tool(self) -> None:
        tools = {
            "tools": [
                {
                    "toolSpec": {
                        "name": "reply",
                        "description": "Answer here.",
                        "inputSchema": {"json": SCHEMA},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "reply"}},
        }
        req, _ = converse.to_openai(_request(toolConfig=tools))
        assert req["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "reply",
                    "description": "Answer here.",
                    "parameters": SCHEMA,
                },
            }
        ]
        assert req["tool_choice"] == {"type": "function", "function": {"name": "reply"}}

    @pytest.mark.parametrize(
        ("choice", "expected"), [("auto", "auto"), ("any", "required")]
    )
    def test_tool_choice_modes(self, choice: str, expected: str) -> None:
        spec = {"toolSpec": {"name": "t", "inputSchema": {"json": SCHEMA}}}
        config = {"tools": [spec], "toolChoice": {choice: {}}}
        req, _ = converse.to_openai(_request(toolConfig=config))
        assert req["tool_choice"] == expected

    def test_multi_turn_with_tool_use_and_result(self) -> None:
        messages = [
            {"role": "user", "content": [{"text": "Weather?"}]},
            {
                "role": "assistant",
                "content": [
                    {"text": "Checking."},
                    {"toolUse": {"toolUseId": "t1", "name": "w", "input": {"c": "x"}}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": "t1",
                            "content": [{"text": "sunny"}, {"json": {"t": 20}}],
                        }
                    },
                    {"text": "Thanks"},
                ],
            },
        ]
        req, _ = converse.to_openai({"messages": messages})
        assert req["messages"] == [
            {"role": "user", "content": "Weather?"},
            {
                "role": "assistant",
                "content": "Checking.",
                "tool_calls": [
                    {
                        "id": "t1",
                        "type": "function",
                        "function": {"name": "w", "arguments": '{"c": "x"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "t1", "content": 'sunny\n{"t": 20}'},
            {"role": "user", "content": "Thanks"},
        ]

    @pytest.mark.parametrize("block", ["image", "document", "video"])
    def test_media_is_rejected(self, block: str) -> None:
        body = {"messages": [{"role": "user", "content": [{block: {}}]}]}
        with pytest.raises(BedrockError) as err:
            converse.to_openai(body)
        assert err.value.code == "ValidationException"
        assert block in err.value.message

    def test_settings_the_local_model_cannot_use_are_ignored(self) -> None:
        body = _request(
            guardrailConfig={"guardrailIdentifier": "g"},
            additionalModelRequestFields={"reasoning": True},
            system=[{"text": "s"}, {"cachePoint": {"type": "default"}}],
        )
        req, ignored = converse.to_openai(body)
        assert req["messages"][0] == {"role": "system", "content": "s"}
        assert ignored == [
            "system.cachePoint",
            "guardrailConfig",
            "additionalModelRequestFields",
        ]

    def test_no_messages_is_a_validation_error(self) -> None:
        with pytest.raises(BedrockError):
            converse.to_openai({"messages": []})


class TestResponse:
    def test_text_reply(self) -> None:
        reply = converse.from_openai(
            _completion({"role": "assistant", "content": '{"answer": "ok"}'}),
            latency_ms=42,
        )
        assert reply.body == {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [{"text": '{"answer": "ok"}'}],
                }
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 12, "outputTokens": 4, "totalTokens": 16},
            "metrics": {"latencyMs": 42},
        }
        assert reply.schema_miss is False

    def test_tool_call_reply(self) -> None:
        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "reply", "arguments": '{"answer": "ok"}'},
        }
        # With a named tool_choice vLLM may say "stop"; the tool call decides.
        completion = _completion(
            {"role": "assistant", "content": None, "tool_calls": [call]}
        )
        reply = converse.from_openai(completion, latency_ms=1)
        assert reply.body["output"]["message"]["content"] == [
            {
                "toolUse": {
                    "toolUseId": "call_1",
                    "name": "reply",
                    "input": {"answer": "ok"},
                }
            }
        ]
        assert reply.body["stopReason"] == "tool_use"

    def test_reasoning_comes_first(self) -> None:
        msg = {"role": "assistant", "content": "x", "reasoning_content": "hmm"}
        reply = converse.from_openai(_completion(msg), latency_ms=1)
        assert reply.body["output"]["message"]["content"] == [
            {"reasoningContent": {"reasoningText": {"text": "hmm"}}},
            {"text": "x"},
        ]

    @pytest.mark.parametrize(
        ("finish", "extra", "stop_reason"),
        [
            ("length", {}, "max_tokens"),
            ("stop", {"stop_reason": "END"}, "stop_sequence"),
            ("content_filter", {}, "content_filtered"),
        ],
    )
    def test_stop_reasons(self, finish: str, extra: dict, stop_reason: str) -> None:
        completion = _completion({"role": "assistant", "content": "x"}, finish, **extra)
        reply = converse.from_openai(completion, latency_ms=1)
        assert reply.body["stopReason"] == stop_reason

    def test_unparseable_structured_reply_is_a_schema_miss(self) -> None:
        completion = _completion({"role": "assistant", "content": "not json"})
        reply = converse.from_openai(completion, latency_ms=1, structured=True)
        # Returned as produced, so the app's own validation fails as in production.
        assert reply.body["output"]["message"]["content"] == [{"text": "not json"}]
        assert reply.schema_miss is True

    def test_unparseable_tool_arguments_are_a_schema_miss(self) -> None:
        call = {
            "id": "c",
            "type": "function",
            "function": {"name": "r", "arguments": "{"},
        }
        completion = _completion(
            {"role": "assistant", "content": None, "tool_calls": [call]}
        )
        reply = converse.from_openai(completion, latency_ms=1)
        assert reply.body["output"]["message"]["content"][0]["toolUse"]["input"] == {}
        assert reply.schema_miss is True
