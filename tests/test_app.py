from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def test_missing_key_does_not_ask_for_one(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert not app.exception
    assert len(app.text_input) == 0
    assert len(app.chat_input) == 0
    info = " ".join(element.value for element in app.info)
    assert "OPENAI_API_KEY" in info


def test_configured_key_is_not_shown(monkeypatch):
    marker = "server-side-test-key"
    monkeypatch.setenv("OPENAI_API_KEY", marker)
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert not app.exception
    assert len(app.chat_input) == 1
    assert len(app.text_input) == 0
    assert marker not in str(app)


def test_app_password_gates_the_chat(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "server-side-test-key")
    monkeypatch.setenv("APP_PASSWORD", "gate-pass-value")
    locked = AppTest.from_file(APP, default_timeout=30).run()
    assert not locked.exception
    assert len(locked.chat_input) == 0
    assert "server-side-test-key" not in str(locked)
    assert "gate-pass-value" not in str(locked)

    locked.text_input[0].set_value("gate-pass-value").run()
    assert len(locked.chat_input) == 1
    visible = " ".join(
        element.value
        for element in (*locked.markdown, *locked.info, *locked.error, *locked.title)
    )
    assert "gate-pass-value" not in visible
    assert "server-side-test-key" not in visible


def test_app_password_must_differ_from_api_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "server-side-test-key")
    monkeypatch.setenv("APP_PASSWORD", "server-side-test-key")
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    assert len(app.chat_input) == 0
    assert any("APP_PASSWORD" in element.value for element in app.error)
