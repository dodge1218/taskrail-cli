#!/bin/sh
# From the PC: sh install.sh HOST COMMIT   -> installs that TaskRail commit for one arm at ROOT/trk/<short sha> on HOST
set -e
S=$(git rev-parse --short=7 "$2")
git archive --prefix=src/ "$2" | ssh "$1" "set -e; mkdir -p ~/tr-s4/trk/$S; cd ~/tr-s4; tar x -C trk/$S; bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /opt --bind trk/$S /opt/taskrail --tmpfs /tmp sh -c '/usr/bin/python3 -m venv /opt/taskrail/venv && /opt/taskrail/venv/bin/pip install -q --no-cache-dir /opt/taskrail/src && /opt/taskrail/venv/bin/taskrail help | head -1'; rm -rf trk/$S/src"   # no repository copy where an agent could read solutions or hidden checks
echo "$S"
