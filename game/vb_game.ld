/* Game ROM layout: the same memory map as engine/vb/vb.ld.
 *
 * The renderer stays in ROM. Copying it to work RAM made no measurable difference
 * in Lemur (identical frame histogram), cost 10 KB of RAM, and ROM code can't call
 * work RAM directly: jal reaches 32 MB and the two regions sit just past that.
 * Whether real hardware would gain from it is untested. */
OUTPUT_FORMAT("elf32-v810", "elf32-v810", "elf32-v810")
OUTPUT_ARCH(v810)
ENTRY(_start)

MEMORY
{
    wram (rw) : ORIGIN = 0x05000000, LENGTH = 64K
    rom  (rx) : ORIGIN = 0x07000000, LENGTH = DEFINED(halo_rom_size) ? halo_rom_size : 2M
}

__stack = ORIGIN(wram) + LENGTH(wram) - 64;

SECTIONS
{
    .text : ALIGN(4)
    {
        *(.text .text.*)
        *(.rodata .rodata.*)
        . = ALIGN(4);
    } > rom

    __data_lma = LOADADDR(.data);
    .data : ALIGN(4)
    {
        __data_start = .;
        *(.data .data.* .sdata .sdata.*)
        . = ALIGN(4);
        __data_end = .;
    } > wram AT> rom

    .bss (NOLOAD) : ALIGN(4)
    {
        __bss_start = .;
        *(.bss .bss.* .sbss .sbss.* COMMON)
        . = ALIGN(4);
        __bss_end = .;
    } > wram

    __gp = __data_start + 0x8000;
    __tp = __data_start;

    .rominfo ORIGIN(rom) + LENGTH(rom) - 0x220 : { KEEP(*(.rominfo)) } > rom
    .vbvectors ORIGIN(rom) + LENGTH(rom) - 0x200 : { KEEP(*(.vbvectors)) } > rom
    ASSERT(LOADADDR(.data) + SIZEOF(.data) <= ADDR(.rominfo), "Game data exceeds the selected ROM capacity")

    /DISCARD/ : { *(.comment) *(.note*) }
}
