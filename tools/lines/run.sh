#!/bin/bash
# One-command launcher of find_lines.py (search for narrow spectral features in RATAN-600 scans).
# Data are only read; results go to $LINES_OUT (default ~/lines-out), never into the clone.
#
#   bash tools/lines/run.sh 2014-10-01 2014-10-10 [options]  check one scan, then the search over the period in the background
#   bash tools/lines/run.sh check [options]                  one scan of the latest (or --day) day, printed
#   bash tools/lines/run.sh locate [options]                 look for files of 10-12 May 1996 under /data (names only)
#   bash tools/lines/run.sh test                             self-test on the scans in the clone (about 1 minute)
#
# Environment: LINES_ROOT  data tree YYYY/MM/*.fits (default /data/obs/ratan-600/sspc/sun/level1)
#              LINES_OUT   where result folders are made (default ~/lines-out)
#              FG=1        run the search in the foreground instead of the background
# Options are passed to find_lines.py: --thr 5, --min-amp 0.03, --plots 20, --inject 0.1,0.1, --limit N, --day ...
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${LINES_ROOT:-/data/obs/ratan-600/sspc/sun/level1}"
OUTBASE="${LINES_OUT:-$HOME/lines-out}"
PY="${PYTHON:-python3}"

die() { echo "error: $*" >&2; exit 1; }

command -v "$PY" >/dev/null || die "python3 not found"
if ! "$PY" -c "import numpy" 2>/dev/null; then
    echo "numpy is missing: installing it for this user (python3 -m pip install --user numpy)"
    "$PY" -m pip install --user --quiet numpy || die "could not install numpy; ask the administrator for python3-numpy"
fi
REV="$(git -C "$HERE" rev-parse --short HEAD 2>/dev/null || echo unknown)"
IONICE=()
command -v ionice >/dev/null && IONICE=(ionice -c2 -n7)

mode="${1:-}"
case "$mode" in
  ""|-h|--help)
    sed -n '2,15p' "$0"; exit 0 ;;
  test)
    cd "$HERE" && exec nice -n 19 "$PY" -m unittest discover -s "$HERE" -v ;;
  check)
    shift; mkdir -p "$OUTBASE"; cd "$OUTBASE" || exit 1
    exec nice -n 19 "$PY" "$HERE/find_lines.py" check --root "$ROOT" "$@" ;;
  locate)
    shift; mkdir -p "$OUTBASE"; cd "$OUTBASE" || exit 1
    out="locate-$(date +%Y%m%d-%H%M).txt"
    nice -n 19 "$PY" "$HERE/find_lines.py" locate "$@" | tee "$out"
    echo "saved: $OUTBASE/$out"; exit 0 ;;
esac

# search over a period
D0="${1:-}"; D1="${2:-}"
[[ "$D0" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$D1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || die "usage: run.sh FROM TO (YYYY-MM-DD), or check | locate | test"
shift 2
OUT="$OUTBASE/${D0}_${D1}_$(date +%Y%m%d-%H%M)"
mkdir -p "$OUT" || die "cannot create $OUT"
cd "$OUT" || exit 1
echo "code $REV, data $ROOT, results $OUT"

# 1. quick check on one scan of the first day with data: stop here if the data cannot be read
if ! nice -n 19 "$PY" "$HERE/find_lines.py" check --root "$ROOT" --day "$D0" "$@" > check.txt 2>&1; then
    if ! nice -n 19 "$PY" "$HERE/find_lines.py" check --root "$ROOT" "$@" > check.txt 2>&1; then
        cat check.txt; die "check failed (see $OUT/check.txt)"
    fi
fi
grep -E "^(root|day|file|good channels|sources|instrumental|time)" check.txt

# 2. the search: in the background, low priority; follow it with tail -f
CMD=("$PY" "$HERE/find_lines.py" run --root "$ROOT" --from "$D0" --to "$D1" "$@")
{ echo "code $REV"; echo "${CMD[*]}"; } > run.log
if [ "${FG:-0}" = "1" ]; then
    nice -n 19 "${IONICE[@]}" "${CMD[@]}" 2>&1 | tee -a run.log
else
    nohup nice -n 19 "${IONICE[@]}" "${CMD[@]}" >> run.log 2>&1 < /dev/null &
    echo "search started in the background, pid $!"
    echo "progress:  tail -f $OUT/run.log"
    echo "results:   $OUT/candidates.csv, summary.txt, plots/"
fi
