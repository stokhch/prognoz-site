#!/bin/bash
# make_bundle.sh - for the developers: archive of the private forecast code to hand over to an administrator
# who installs the system without GitHub access.  Run in a checkout of stokhch/ratan-forecast:
#   bash /path/to/make_bundle.sh            -> ratan-forecast-<commit>.tar.gz in the current folder
# Only tracked files of the current commit; papers/ (copyrighted articles) and .idea/ are left out.
set -euo pipefail
git rev-parse --is-inside-work-tree >/dev/null
V=$(git rev-parse --short HEAD)
OUT=ratan-forecast-$V.tar.gz
git archive --format=tar --prefix=ratan-forecast/ HEAD -- . ':(exclude)papers' ':(exclude).idea' | gzip -9 > "$OUT"
echo "$OUT: $(du -h "$OUT" | cut -f1), commit $V"
