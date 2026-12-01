#!/bin/sh
# Start bota. Pogadanka idzie przez `claude -p` na subskrypcji z ~/.claude; gdy limit - OpenRouter
# (bierzemy tylko OPENROUTER_API_KEY z ~/.hermes/.env, nic wiecej).
cd "$(dirname "$0")" || exit 1
OPENROUTER_API_KEY=$(grep '^OPENROUTER_API_KEY=' "$HOME/.hermes/.env" | cut -d= -f2- | tr -d '"'"'")
export OPENROUTER_API_KEY
PATH="$HOME/.npm-global/bin:$PATH" exec .venv/bin/python bot.py
