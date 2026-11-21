#!/bin/sh
# Builds the engine for the host, compiles the procedural scene, renders every
# test camera in both eyes, and compares against the float z-buffer reference.
#
# Frames go to a new folder each run, and a failed render stops the script, so
# the comparison can never pass by reading frames left over from an older build.
set -e
cd "$(dirname "$0")/.."
export PATH="/c/msys64/mingw64/bin:$PATH"
OUT=build/host
RUN="$OUT/run-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN/frames"
FLAGS="-std=c99 -O2 -Wall -Wextra -Wconversion -Wno-sign-conversion -DVBE_MAX_NODES=65536 -Iengine/include"

python tools/gen_sintab.py
gcc $FLAGS engine/src/vbe.c engine/host/host_main.c -o "$OUT/vbe_host.exe"
python tools/gen_testscene.py "$OUT/scene.obj" "$OUT/cameras.txt" --faces "${FACES:-3317}"
python tools/bspc.py "$OUT/scene.obj" "$OUT/scene.bin"
"$OUT/vbe_host.exe" "$OUT/scene.bin" "$OUT/cameras.txt" "$RUN/frames" > "$RUN/stats.jsonl"
test -f "$RUN/frames/cam00_L.pgm"
echo "$RUN" > "$OUT/latest.txt"
python tools/ref_compare.py "$OUT/scene.obj" "$OUT/cameras.txt" "$RUN/frames"
