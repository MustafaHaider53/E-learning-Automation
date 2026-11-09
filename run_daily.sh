#!/bin/bash
# ==============================================================================
# Daily Automated Evaluation Script for eLearning Quran Portal
# 1. Fetches today's records from Supabase and populates data/Daily_Evaluation.xlsx
# 2. Runs Playwright automation to enter data into the teacher portal
# ==============================================================================

set -e

cd "$(dirname "$0")"

# Activate Python Virtual Environment
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi

# Extract optional --date argument if passed
TARGET_DATE=""
MAIN_ARGS=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --date)
      TARGET_DATE="$2"
      shift 2
      ;;
    *)
      MAIN_ARGS+=("$1")
      shift
      ;;
  esac
done

echo "=================================================================="
echo ">> [1/2] Fetching today's records from Supabase..."
echo "=================================================================="
if [ -n "$TARGET_DATE" ]; then
    python -m src.fetch_supabase_daily --date "$TARGET_DATE"
else
    python -m src.fetch_supabase_daily
fi

echo ""
echo "=================================================================="
echo ">> [2/2] Running portal entry automation..."
echo "=================================================================="
python -m src.main --file data/Daily_Evaluation.xlsx "${MAIN_ARGS[@]}"

echo ""
echo ">> [OK] Daily evaluation run complete!"
