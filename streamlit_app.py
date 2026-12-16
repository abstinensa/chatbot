import hmac
import os
import sys

import streamlit as st
from openai import APIConnectionError, APIError, OpenAI, RateLimitError

from chat import build_api_messages, resolve_api_key, validate_user_prompt

st.set_page_config(page_title="Chatbot", page_icon="💬")
st.title("💬 Chatbot")
st.write(
    "This chatbot calls OpenAI's GPT-3.5 model from the server. "
    "Set OPENAI_API_KEY in the server environment or in Streamlit secrets. "
    "The key is not entered in this page."
)


def server_setting(name: str) -> str:
    secret_value = ""
    try:
        raw = st.secrets[name]
    except (KeyError, FileNotFoundError):
        raw = ""
    if raw:
        secret_value = str(raw)
    return resolve_api_key(os.environ.get(name), secret_value, name=name)


try:
    api_key = server_setting("OPENAI_API_KEY")
    app_password = server_setting("APP_PASSWORD")
except ValueError as exc:
    st.error(str(exc))
    st.stop()

if not api_key:
    st.info("Set OPENAI_API_KEY for the server process, then reload this page.", icon="🗝️")
    st.stop()

if app_password and hmac.compare_digest(app_password, api_key):
    st.error("APP_PASSWORD must be different from OPENAI_API_KEY.")
    st.stop()

if app_password:
    entered = st.text_input("App password", type="password")
    if not hmac.compare_digest(entered, app_password):
        st.info("Enter the app password to continue.")
        st.stop()

client = OpenAI(api_key=api_key)

if "messages" not in st.session_state:
    st.session_state.messages = []
st.session_state.messages = build_api_messages(st.session_state.messages)

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"], unsafe_allow_html=False)

if prompt := st.chat_input("What is up?"):
    try:
        prompt = validate_user_prompt(prompt)
    except ValueError as exc:
        st.warning(str(exc))
        st.stop()

    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt, unsafe_allow_html=False)

    try:
        stream = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=build_api_messages(st.session_state.messages),
            stream=True,
        )
        with st.chat_message("assistant"):
            response = st.write_stream(stream)
    except RateLimitError:
        st.error("The model provider rate-limited the request. Try again later.")
        st.stop()
    except APIConnectionError:
        st.error("Could not reach the model provider.")
        st.stop()
    except APIError:
        st.error("The model provider rejected the request. Check OPENAI_API_KEY on the server.")
        st.stop()
    except Exception as exc:
        print(f"model request failed: {type(exc).__name__}", file=sys.stderr)
        st.error("The model request failed. Check the server configuration and try again.")
        st.stop()

    if isinstance(response, str) and response.strip():
        st.session_state.messages.append({"role": "assistant", "content": response})
        st.session_state.messages = build_api_messages(st.session_state.messages)
