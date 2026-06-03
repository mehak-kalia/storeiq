#!/bin/bash
# run.sh — Process all CCTV clips and feed events into the Intelligence API
# Usage: bash run.sh
# Prereqs: venv activated, API running on localhost:8000

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VIDEO_DIR="${VIDEO_DIR:-$SCRIPT_DIR/../data/video}"
API_BASE="${API_BASE:-http://localhost:8000}"
STORE_ID="${STORE_ID:-ST1008}"
VIDEO_START="${VIDEO_START:-2026-04-10T20:10:00}"

echo "============================================"
echo "  Store Intelligence — Detection Pipeline"
echo "  Store: $STORE_ID"
echo "  Video dir: $VIDEO_DIR"
echo "  API: $API_BASE"
echo "============================================"

# Wait for API to be ready
echo "Waiting for API..."
for i in $(seq 1 30); do
    if curl -sf "$API_BASE/health" > /dev/null 2>&1; then
        echo "API is ready."
        break
    fi
    sleep 2
done

# Process each video
cd "$SCRIPT_DIR"

python3 run_pipeline.py \
    --video-dir "$VIDEO_DIR" \
    --api-base "$API_BASE" \
    --store-id "$STORE_ID" \
    --video-start "$VIDEO_START"

echo "Pipeline complete."
echo "Check results: curl $API_BASE/stores/$STORE_ID/metrics"
