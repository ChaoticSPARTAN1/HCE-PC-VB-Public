#!/bin/sh
# Builds the renderer benchmark ROM and reports the status block address.
set -e
cd "$(dirname "$0")/.."
B=tools-local/vuengine-tools/win/gcc/bin
OUT=build/bench
mkdir -p "$OUT"
FLAGS="-mv810 -std=gnu99 -O2 -ffreestanding -fomit-frame-pointer -fno-delete-null-pointer-checks -DVBE_NO_STATS -DVBE_XSHIFT=1 -DVBE_OCC_MIN=48 -Wall -Wextra -Iengine/include -Iengine/src -Igame"
"$B/v810-gcc.exe" $FLAGS -c engine/src/vbe.c -o "$OUT/vbe.o"
"$B/v810-gcc.exe" $FLAGS -c game/bench.c -o "$OUT/bench.o"
"$B/v810-gcc.exe" $FLAGS -c game/platform_vb.c -o "$OUT/platform_vb.o"
"$B/v810-as.exe" engine/vb/crt0.s -o "$OUT/crt0.o"
"$B/v810-as.exe" -I build/gen game/arena_blob.s -o "$OUT/arena_blob.o"
"$B/v810-gcc.exe" -mv810 -nostartfiles -nostdlib -T game/vb_game.ld \
    "$OUT/crt0.o" "$OUT/bench.o" "$OUT/platform_vb.o" "$OUT/vbe.o" "$OUT/arena_blob.o" -lgcc \
    -Wl,-Map="$OUT/bench.map" -o "$OUT/bench.elf"
"$B/v810-objcopy.exe" -O binary --gap-fill 0xFF -j .text -j .data -j .rominfo -j .vbvectors \
    "$OUT/bench.elf" "$OUT/bench.vb"
"$B/v810-nm.exe" "$OUT/bench.elf" | grep -i status_block
