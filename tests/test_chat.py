import pytest

from chat import (
    MAX_MESSAGES,
    MAX_USER_CHARS,
    build_api_messages,
    resolve_api_key,
    validate_user_prompt,
)


def test_env_key_wins_over_secret():
    assert resolve_api_key("from-env", "from-secret") == "from-env"


def test_secret_is_used_when_env_is_empty():
    assert resolve_api_key("  ", "from-secret") == "from-secret"


def test_missing_key_is_empty():
    assert resolve_api_key(None, None) == ""


def test_key_with_internal_space_is_rejected():
    with pytest.raises(ValueError, match="single token"):
        resolve_api_key("abc def", None)


def test_prompt_limits():
    assert validate_user_prompt("  hello \r\n") == "hello"
    assert len(validate_user_prompt("a" * MAX_USER_CHARS)) == MAX_USER_CHARS
    with pytest.raises(ValueError, match="too long"):
        validate_user_prompt("a" * (MAX_USER_CHARS + 1))
    with pytest.raises(ValueError, match="empty"):
        validate_user_prompt("   ")
    with pytest.raises(ValueError, match="control"):
        validate_user_prompt("hello\x00")
    with pytest.raises(ValueError, match="text"):
        validate_user_prompt(None)  # type: ignore[arg-type]


def test_messages_drop_unexpected_roles_and_trim():
    history = [{"role": "system", "content": "ignore"}]
    history.extend({"role": "user", "content": f"m{i}"} for i in range(MAX_MESSAGES + 5))
    history.append({"role": "tool", "content": "nope"})
    cleaned = build_api_messages(history)
    assert len(cleaned) == MAX_MESSAGES
    assert cleaned[0]["content"] == "m5"
    assert all(item["role"] in {"user", "assistant"} for item in cleaned)
    assert build_api_messages("nope") == []
