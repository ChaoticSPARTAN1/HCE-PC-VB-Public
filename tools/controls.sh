#!/bin/sh
# Negative and equivalence controls for the host test. Run after host_test.sh.
#  1. Occlusion culling off must give byte-identical frames (culling is conservative).
#  2. BSP visiting order reversed must FAIL the reference comparison.
#  3. Open-span tracking disabled must FAIL the reference comparison.
#
# A control only passes on real evidence: a build or render that produces no
# frames is a control failure, never "detected".
cd "$(dirname "$0")/.."
export PATH="/c/msys64/mingw64/bin:$PATH"
OUT=build/host
RUN=$(cat "$OUT/latest.txt") || { echo "run host_test.sh first"; exit 1; }
C="$RUN/controls"
mkdir -p "$C/noocc" "$C/reverse" "$C/nospan"
FLAGS="-std=c99 -O2 -DVBE_MAX_NODES=65536 -Iengine/include -Iengine/src"
status=0

gcc $FLAGS -DVBE_OCC_MIN=0x7FFFFFFF engine/src/vbe.c engine/host/host_main.c -o "$C/noocc.exe" || status=1
"$C/noocc.exe" "$OUT/scene.bin" "$OUT/cameras.txt" "$C/noocc" > "$C/noocc.jsonl" || status=1
if [ ! -f "$C/noocc/cam00_L.pgm" ]; then
    echo "control 1 FAIL: produced no frames"
    status=1
elif diff -rq "$RUN/frames" "$C/noocc" > /dev/null; then
    echo "control 1 PASS: occlusion off is byte-identical"
else
    echo "control 1 FAIL: occlusion culling changed the image"
    status=1
fi

python tools/make_controls.py "$C" || exit 1

for name in reverse nospan; do
    if ! gcc $FLAGS "$C/$name.c" engine/host/host_main.c -o "$C/$name.exe"; then
        echo "control $name FAIL: did not build"
        status=1
        continue
    fi
    "$C/$name.exe" "$OUT/scene.bin" "$OUT/cameras.txt" "$C/$name" > /dev/null
    if [ ! -f "$C/$name/cam00_L.pgm" ]; then
        echo "control $name FAIL: produced no frames"
        status=1
        continue
    fi
    python tools/ref_compare.py "$OUT/scene.obj" "$OUT/cameras.txt" "$C/$name" > "$C/$name.txt" 2>&1
    last=$(tail -1 "$C/$name.txt")
    case "$last" in
        "worst mismatch"*"over 0.50%: 0 of"*)
            echo "control $name FAIL: comparison did not detect the break ($last)"
            status=1 ;;
        "worst mismatch"*)
            echo "control $name PASS: detected, $last" ;;
        *)
            echo "control $name FAIL: comparison did not finish ($last)"
            status=1 ;;
    esac
done
exit $status
