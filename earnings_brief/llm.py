"""Model backends. Each takes a prompt and a JSON schema and returns parsed JSON."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request


class ModelError(RuntimeError):
    pass


def ask(system: str, prompt: str, schema: dict, model: str = "") -> dict:
    """Use an OpenAI-compatible endpoint when LLM_BASE_URL is set, else the Claude Code CLI."""
    if os.environ.get("LLM_BASE_URL"):
        return _openai_compatible(system, prompt, schema, model)
    return _claude_cli(system, prompt, schema, model)


def describe(model: str = "") -> str:
    if os.environ.get("LLM_BASE_URL"):
        return model or os.environ.get("LLM_MODEL", "unnamed model")
    return f"Claude ({model or 'opus'}, through Claude Code)"


def _claude_cli(system: str, prompt: str, schema: dict, model: str) -> dict:
    command = [
        "claude", "--print", "--output-format", "json", "--model", model or "opus",
        "--system-prompt", system, "--json-schema", json.dumps(schema),
        "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
    ]
    # An empty folder, no tools and no settings, so nothing local leaks into the prompt.
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}  # allow running inside a session
    with tempfile.TemporaryDirectory() as empty:
        try:
            run = subprocess.run(
                command, input=prompt, capture_output=True, text=True, cwd=empty, env=env, timeout=1500
            )
        except FileNotFoundError as err:
            raise ModelError(
                "No model available. Install Claude Code and sign in, or set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL."
            ) from err
    try:
        reply = json.loads(run.stdout)
    except json.JSONDecodeError as err:
        raise ModelError(f"Claude Code failed: {(run.stderr or run.stdout)[-600:]}") from err
    if isinstance(reply, list):
        reply = next((e for e in reversed(reply) if e.get("type") == "result"), {})
    if reply.get("is_error"):
        raise ModelError(f"Claude Code failed: {reply.get('result')}")
    if isinstance(reply.get("structured_output"), dict):
        return reply["structured_output"]
    return parse_json(reply.get("result") or "")


def _openai_compatible(system: str, prompt: str, schema: dict, model: str) -> dict:
    model = model or os.environ.get("LLM_MODEL", "")
    if not model:
        raise ModelError("Set LLM_MODEL to the model your endpoint should use.")
    body = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt + "\n\nReply with JSON only, matching this schema:\n" + json.dumps(schema)},
        ],
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ.get("LLM_API_KEY", "none"),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=1500) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as err:
        raise ModelError(f"Model endpoint returned {err.code}: {err.read()[:400]!r}") from err
    except urllib.error.URLError as err:
        raise ModelError(f"Could not reach the model endpoint: {err.reason}") from err
    return parse_json(reply["choices"][0]["message"]["content"])


def parse_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ModelError(f"The model did not return JSON: {text[:300]!r}")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as err:
        raise ModelError(f"The model returned broken JSON: {err}") from err
