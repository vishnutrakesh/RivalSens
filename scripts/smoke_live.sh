#!/usr/bin/env bash
# Runs the live integration smoke tests (skipped automatically without credentials).
cd "$(dirname "$0")/.." && python -m pytest tests/test_live_smoke.py -v -rs
