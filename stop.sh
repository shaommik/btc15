#!/bin/bash
pkill -f paper_trader.py 2>/dev/null && echo "paper_trader.py stopped." || echo "paper_trader.py was not running."
pkill -f dashboard.py    2>/dev/null && echo "dashboard.py stopped."    || echo "dashboard.py was not running."
