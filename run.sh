#!/bin/zsh
# Run daily eLearning Quran evaluation automation
#
# Usage:
#   ./run.sh --file data/sample.csv --dry-run
#   ./run.sh --file data/template.xlsx
#   ./run.sh --file data/template.xlsx --only-failed

cd "$(dirname "$0")"
.venv/bin/python -m src.main "$@"

