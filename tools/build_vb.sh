#!/bin/sh
# Builds build/v810/vbe-bench.vb from the host test scene. Run host_test.sh first.
set -e
cd "$(dirname "$0")/.."
B=tools-local/vuengine-tools/win/gcc/bin
OUT=build/v810
mkdir -p "$OUT"
FLAGS="-mv810 -std=gnu99 -O2 -ffreestanding -fomit-frame-pointer -fno-delete-null-pointer-checks -DVBE_NO_STATS -Wall -Wextra -Iengine/include -Iengine/src -I$OUT"

python tools/gen_camtab.py build/host/cameras.txt "$OUT/cams.h"
"$B/v810-gcc.exe" $FLAGS -c engine/src/vbe.c -o "$OUT/vbe.o"
"$B/v810-gcc.exe" $FLAGS -c engine/vb/vb_main.c -o "$OUT/vb_main.o"
"$B/v810-as.exe" engine/vb/crt0.s -o "$OUT/crt0.o"
"$B/v810-as.exe" -I build/host engine/vb/level_blob.s -o "$OUT/level_blob.o"
"$B/v810-gcc.exe" -mv810 -nostartfiles -nostdlib -T engine/vb/vb.ld \
    "$OUT/crt0.o" "$OUT/vb_main.o" "$OUT/vbe.o" "$OUT/level_blob.o" -lgcc \
    -Wl,-Map="$OUT/vbe-bench.map" -o "$OUT/vbe-bench.elf"
"$B/v810-objcopy.exe" -O binary --gap-fill 0xFF -j .text -j .data -j .rominfo -j .vbvectors \
    "$OUT/vbe-bench.elf" "$OUT/vbe-bench.vb"
"$B/v810-size.exe" -A "$OUT/vbe-bench.elf" | grep -E '^\.|Total'
wc -c "$OUT/vbe-bench.vb"
sha256sum "$OUT/vbe-bench.vb"
