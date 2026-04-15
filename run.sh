#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "Starting BTC15 Paper Trader..."
echo "Dashboard will open in a new terminal window"

# Start dashboard in a new terminal window (macOS / Linux fallback)
osascript -e "tell app \"Terminal\" to do script \"cd '$(pwd)' && python3 dashboard.py\"" 2>/dev/null || \
  gnome-terminal -- bash -c "python3 dashboard.py; read" 2>/dev/null || \
  xterm -e "python3 dashboard.py" &

# Give dashboard a moment to open
sleep 1

# Start main bot (foreground)
python3 paper_trader.py
