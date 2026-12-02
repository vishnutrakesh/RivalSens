#!/usr/bin/env bash
# Start backend (8000) and frontend (8501) locally.  Usage: bash scripts/run_all.sh
set -e
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
export BACKEND_URL=${BACKEND_URL:-http://localhost:8000}
uvicorn backend.main:app --port 8000 &
BACK=$!
trap "kill $BACK" EXIT
sleep 2
streamlit run frontend/app.py --server.port 8501
