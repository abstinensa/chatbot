# 💬 Chatbot template

A simple Streamlit app that shows how to build a chatbot using OpenAI's GPT-3.5.

[![Open in Streamlit](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://chatbot-template.streamlit.app/)

### How to run it on your own machine

1. Install the requirements

   ```
   $ pip install -r requirements.txt
   ```

2. Set a server-side API key. The page does not ask for it.

   ```
   $ export OPENAI_API_KEY="your key"
   ```

   Keep the real key out of the repository. `.env` is gitignored. See `.env.example`.
   If other people can open the app, also set `APP_PASSWORD` so they cannot spend the key.

3. Run the app

   ```
   $ streamlit run streamlit_app.py
   ```
