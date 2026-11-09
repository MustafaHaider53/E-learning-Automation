#!/bin/zsh
# Records a manual session in Chrome (clicks, fields, scrolls, screenshots, page HTML).
#   ./record.sh "https://your-site-url"
cd "$(dirname "$0")"
.venv/bin/python record.py "${1:-about:blank}"
