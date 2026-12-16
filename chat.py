"""Message and API-key handling for the chatbot.

The key stays on the server. User text is checked before it is stored or sent.
"""

from __future__ import annotations

import re

MAX_USER_CHARS = 4000
MAX_ASSISTANT_CHARS = 16000
MAX_MESSAGES = 40
_ALLOWED_ROLES = {"user", "assistant"}
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def resolve_api_key(
    env_value: str | None,
    secret_value: str | None,
    *,
    name: str = "OPENAI_API_KEY",
) -> str:
    """Return a server-side secret, preferring the environment."""
    for candidate in (env_value, secret_value):
        if candidate is None:
            continue
        text = str(candidate).strip()
        if not text:
            continue
        if any(character.isspace() for character in text):
            raise ValueError(f"{name} must be a single token without spaces.")
        return text
    return ""


def validate_user_prompt(prompt: str) -> str:
    """Return a prompt that is safe to store and send, or raise ValueError."""
    if not isinstance(prompt, str):
        raise ValueError("Message must be text.")
    text = prompt.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError("Message is empty.")
    if _CONTROL_CHARS.search(text):
        raise ValueError("Message contains unsupported control characters.")
    if len(text) > MAX_USER_CHARS:
        raise ValueError(f"Message is too long (maximum {MAX_USER_CHARS} characters).")
    return text


def build_api_messages(history: object) -> list[dict[str, str]]:
    """Keep only user and assistant text, capped in size and count."""
    if not isinstance(history, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in _ALLOWED_ROLES or not isinstance(content, str):
            continue
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        content = _CONTROL_CHARS.sub("", content).strip()
        if not content:
            continue
        limit = MAX_USER_CHARS if role == "user" else MAX_ASSISTANT_CHARS
        if len(content) > limit:
            content = content[:limit]
        cleaned.append({"role": role, "content": content})
    if len(cleaned) > MAX_MESSAGES:
        cleaned = cleaned[-MAX_MESSAGES:]
    return cleaned
