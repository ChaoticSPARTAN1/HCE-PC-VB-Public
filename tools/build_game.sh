#!/bin/sh
# Builds Ironlight: generated data, the Virtual Boy ROM, and the PC test build.
set -e
cd "$(dirname "$0")/.."
export PATH="/c/msys64/mingw64/bin:$PATH"
B=tools-local/vuengine-tools/win/gcc/bin
GEN=build/gen
OUT=build/game
mkdir -p "$GEN" "$OUT"

python tools/gen_mechanics.py
python tools/gen_arenas.py
if [ ! -f "$GEN/art.c" ] || [ tools/gen_art.py -nt "$GEN/art.c" ]; then
    python tools/gen_art.py
fi

COMMON="-DVBE_XSHIFT=1 -DVBE_OCC_MIN=48 -Iengine/include -Iengine/src -Igame -I$GEN"
FLAGS="-mv810 -std=gnu99 -O2 -ffreestanding -fomit-frame-pointer -fno-delete-null-pointer-checks -DVBE_NO_STATS -Wall -Wextra $COMMON"
SOURCES="game/main game/menu game/hud game/view game/sim game/bots game/vehicle game/world game/fixmath game/audio game/link game/platform_vb"

OBJECTS="$OUT/crt0.o $OUT/arena_blob.o $OUT/vbe.o $OUT/art.o"
"$B/v810-as.exe" engine/vb/crt0.s -o "$OUT/crt0.o"
"$B/v810-as.exe" -I "$GEN" game/arena_blob.s -o "$OUT/arena_blob.o"
"$B/v810-gcc.exe" $FLAGS -c engine/src/vbe.c -o "$OUT/vbe.o"
"$B/v810-gcc.exe" $FLAGS -w -c "$GEN/art.c" -o "$OUT/art.o"
for s in $SOURCES; do
    o="$OUT/$(basename "$s").o"
    "$B/v810-gcc.exe" $FLAGS -c "$s.c" -o "$o"
    OBJECTS="$OBJECTS $o"
done
"$B/v810-gcc.exe" -mv810 -nostartfiles -nostdlib -T game/vb_game.ld $OBJECTS -lgcc \
    -Wl,-Map="$OUT/ironlight.map" -o "$OUT/ironlight.elf"
"$B/v810-objcopy.exe" -O binary --gap-fill 0xFF -j .text -j .data -j .rominfo -j .vbvectors \
    "$OUT/ironlight.elf" "$OUT/ironlight.vb"
"$B/v810-size.exe" -A "$OUT/ironlight.elf" | grep -E '^\.(text|data|bss)'
"$B/v810-nm.exe" "$OUT/ironlight.elf" | grep -i status_block

gcc -std=gnu99 -O2 -Wall -Wextra -Wno-unused-parameter $COMMON \
    engine/src/vbe.c "$GEN/art.c" game/main.c game/menu.c game/hud.c game/view.c game/sim.c \
    game/bots.c game/vehicle.c game/world.c game/fixmath.c game/audio.c game/link.c \
    game/platform_host.c -o "$OUT/ironlight_host.exe"
echo built
