"""Decode benchmark against an OpenAI-style /v1/completions server.

usage: python bench.py <base_url> <model> <label> [big]
Prints one JSON line per measurement; same method for llama.cpp and vLLM.
"""

import concurrent.futures as cf
import json
import sys
import time
import urllib.request

base, model, label = sys.argv[1], sys.argv[2], sys.argv[3]


def complete(prompt, n):
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "max_tokens": n,
            "temperature": 0,
            "ignore_eos": True,
        }
    ).encode()
    req = urllib.request.Request(
        base + "/v1/completions", body, {"Content-Type": "application/json"}
    )
    t = time.perf_counter()
    r = json.load(urllib.request.urlopen(req, timeout=1800))
    dt = time.perf_counter() - t
    toks = r["usage"]["completion_tokens"]
    assert toks == n, f"expected {n} tokens, got {toks}"
    return dt, r.get("timings", {}), r["usage"]["prompt_tokens"]


short = "Write a Python function that parses an ISO 8601 date string."
# ~4k-token prompt, like a small agent system prompt
long_ = (
    "def handler(event, context):\n    return {'status': 200, 'body': event}\n" * 190
    + "\nExplain what the code above does."
)

complete(short, 8)  # warmup
out = {"label": label}
runs = [complete(short, 64) for _ in range(3)]
out["decode_tok_s_wall"] = round(sorted(64 / r[0] for r in runs)[1], 1)  # median
if runs[1][1]:
    out["decode_tok_s_server"] = round(runs[1][1]["predicted_per_second"], 1)

# new suffix, so the prompt is processed, not served from cache
dt, tm, ptoks = complete(long_ + " (1)", 64)
out["long_prompt_tokens"] = ptoks
out["long_total_s"] = round(dt, 2)
if tm:
    out["prefill_tok_s"] = round(tm["prompt_per_second"], 0)
    out["long_decode_tok_s"] = round(tm["predicted_per_second"], 1)

with cf.ThreadPoolExecutor(2) as ex:  # two agents/requests at once
    t = time.perf_counter()
    list(ex.map(lambda i: complete(short + f" v{i}", 64), range(2)))
    out["two_parallel_aggregate_tok_s"] = round(128 / (time.perf_counter() - t), 1)
print(json.dumps(out))

# 4th arg: agent-sized prompt (~14k tokens), fills most of the 16k KV cache
if len(sys.argv) > 4:
    big = (
        "def handler(event, context):\n    return {'status': 200, 'body': event}\n"
        * 665
        + "\nExplain what the code above does."
    )
    dt, tm, ptoks = complete(big, 64)
    print(
        json.dumps(
            {
                "label": label,
                "agent_prompt_tokens": ptoks,
                "agent_total_s": round(dt, 1),
                "agent_prefill_tok_s": round(tm.get("prompt_per_second", 0)),
                "agent_decode_tok_s": round(tm.get("predicted_per_second", 0), 1),
            }
        )
    )
