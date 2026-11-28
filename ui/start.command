#!/bin/bash
# Double-click launcher for the Twine demo page (macOS).
# Start the assistant first (for example `docker compose up --build`), then double-click this file.
cd "$(dirname "$0")/.." || exit 1      # the repo root: the mock workspace and the data live there
echo "Starting the Twine demo page. Press Ctrl+C or close this window to stop it."
python3 ui/serve.py --open
echo
read -r -p "Stopped. Press Return to close this window. "
