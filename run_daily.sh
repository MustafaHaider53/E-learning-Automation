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

# Lock TARGET_DATE once in PKT at start so runs crossing midnight never mismatch dates across steps!
if [ -z "$TARGET_DATE" ]; then
    TARGET_DATE=$(python -c "from datetime import datetime, timezone, timedelta; print(datetime.now(timezone(timedelta(hours=5))).strftime('%Y-%m-%d'))")
fi
echo ">> Run Date (PKT): $TARGET_DATE"

echo "=================================================================="
echo ">> [1/3] Fetching today's records from Supabase (dynamic roster)..."
echo "=================================================================="
python -m src.fetch_supabase_daily --dynamic-roster --date "$TARGET_DATE"

echo ""
echo "=================================================================="
echo ">> [2/3] Running portal entry automation (portal roster auto-match)..."
echo "=================================================================="
set +e
python -m src.main --file data/Daily_Evaluation.xlsx --date "$TARGET_DATE" --filter-by-portal-roster "${MAIN_ARGS[@]}"
BOT_EXIT=$?
set -e

echo ""
echo "=================================================================="
echo ">> [3/3] Building 7-Tab Reconciliation Excel & Changes-Only Alert..."
echo "=================================================================="
python -m src.build_audit_excel --program Mukhayyam --date "$TARGET_DATE" --send-alert || true

echo ""
echo ">> [OK] Daily evaluation run complete!"
exit $BOT_EXIT
