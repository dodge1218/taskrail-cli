#!/bin/sh
# sh fetch.sh HOST BATCH DEST : copies results, calls, bodies, transcripts and TaskRail records (private: they hold prompts)
mkdir -p "$3" && ssh "$1" "cd ~/tr-s4/out && tar c --exclude=home/.openclaw --exclude=__pycache__ --exclude=.git --exclude=home/.npm --exclude=home/.cache $2" | tar x -C "$3"
