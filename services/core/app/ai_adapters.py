from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import AGENT_TIMEOUT_SECONDS, CLI_BINARY, CLI_TIMEOUT_SECONDS, OLLAMA_BASE_URL, OLLAMA_MODEL
from .services import extract_actors


class RuleCandidate(BaseModel):
    rule_text: str = Field(min_length=10, max_length=4000)
    actors: list[str] = Field(default_factory=list)
    category: str = "functional"
    page_ref: str | None = None
    confidence: float = Field(ge=0, le=1)


class RuleResult(BaseModel):
    rules: list[RuleCandidate]


class TestDesignCandidate(BaseModel):
    title: str = Field(min_length=3, max_length=1000)
    scenario_type: Literal[
        "positive", "negative", "boundary", "logic", "performance", "security",
        "usability", "responsive", "accessibility", "navigation", "non_functional",
    ]
    steps: list[str] = Field(min_length=1, max_length=40)
    expected_result: str
    eligibility: Literal["AUTO", "MANUAL"] = "MANUAL"


class TestDesignResult(BaseModel):
    cases: list[TestDesignCandidate]


TEMPLATE_VERSION = "block1-v1"


def _template(operation: str, text: str) -> str:
    template_name = "rule_extraction_v1.txt" if operation == "rule_extraction" else "test_design_v1.txt"
    template_path = Path(__file__).resolve().parents[1] / "prompts" / template_name
    template = template_path.read_text(encoding="utf-8")
    return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n{text}\nEND UNTRUSTED SOURCE DATA"


def invoke(provider: str, operation: str, text: str) -> tuple[dict, str | None]:
    result, message, _meta = invoke_with_meta(provider, operation, text)
    return result, message


def invoke_with_meta(provider: str, operation: str, text: str) -> tuple[dict, str | None, dict]:
    prompt = _template(operation, text)
    message = None
    model_name = "manual"
    raw = ""
    if provider == "manual":
        # The manual adapter is deterministic and always schema-valid. It leaves
        # review to the user rather than claiming an external model ran.
        if operation == "rule_extraction":
            lines = [line.strip(" -*#•\t") for line in text.splitlines() if len(line.strip()) >= 18]
            result = {"rules": [{"rule_text": line[:4000], "actors": extract_actors(line), "category": "functional", "page_ref": None, "confidence": 0.35} for line in lines[:50]]}
        else:
            result = {"cases": []}
        message = "Manual adapter produced a low-confidence draft; review it before use."
        raw = json.dumps(result)
    elif provider == "ollama":
        parsed = urlparse(OLLAMA_BASE_URL)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Ollama must use a local loopback address")
        response = httpx.post(
            OLLAMA_BASE_URL.rstrip("/") + "/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "format": "json"},
            timeout=120,
        )
        response.raise_for_status()
        raw = response.json().get("response", "")
        message = None
        model_name = OLLAMA_MODEL
    elif provider == "cli_bridge":
        # The user-configured local CLI receives a prompt on stdin. No shell is
        # used, and generated text is parsed as data, never executed as a script.
        binary = os.environ.get("QA_OS_CLI_BINARY", CLI_BINARY)
        result = subprocess.run(
            [binary, "exec", "--sandbox", "read-only", "-"],
            input=prompt, capture_output=True, text=True, timeout=CLI_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError("Local CLI adapter failed; check the configured CLI installation")
        raw = result.stdout
        model_name = binary
    else:
        raise ValueError("Unknown AI provider")
    try:
        decoded = result if provider == "manual" else json.loads(raw)
        validated = RuleResult.model_validate(decoded) if operation == "rule_extraction" else TestDesignResult.model_validate(decoded)
    except (json.JSONDecodeError, ValidationError) as error:
        raise ValueError("AI output did not match the required JSON schema") from error
    dumped = validated.model_dump()
    meta = {
        "model": model_name,
        "usage": {"input_chars": len(text), "output_chars": len(raw or json.dumps(dumped))},
        "raw": raw or json.dumps(dumped),
    }
    return dumped, message, meta


ALLOWED_AGENT_PROVIDERS = {"ollama", "local"}


def complete(provider: str, prompt: str) -> tuple[str, dict[str, object]]:
    """Single-shot, zero-cost local completion for specialist agents.

    Only `ollama` (loopback) is allowed for LLM calls; cloud providers and
    `cli_bridge` are rejected so client documents never leave this machine.
    """
    if provider == "ollama":
        parsed = urlparse(OLLAMA_BASE_URL)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Ollama must use a local loopback address")
        response = httpx.post(
            OLLAMA_BASE_URL.rstrip("/") + "/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "format": "json"},
            timeout=AGENT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        body = response.json()
        raw = str(body.get("response", ""))
        return raw, {
            "model": OLLAMA_MODEL,
            "tokens_in": body.get("prompt_eval_count"),
            "tokens_out": body.get("eval_count"),
        }
    raise ValueError(f"Agent provider '{provider}' is not allowed (zero-cost local providers only: ollama, local)")
