#!/bin/zsh
# Called by launchd (see mac/install.sh). Tops up the lesson buffer using
# Claude Code on this Mac - subscription login only, never the paid API.
set -eu
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN
cd "${0:A:h}/.."
exec /usr/bin/caffeinate -i /usr/bin/python3 generate_lessons.py "$@"
