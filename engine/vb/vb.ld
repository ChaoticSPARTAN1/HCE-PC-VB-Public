/* 2MB Virtual Boy ROM. ROM mirrors through 0xFFFFFFFF, so its last 16 bytes
 * are the reset vector and the header sits just below the vector table. */
OUTPUT_FORMAT("elf32-v810", "elf32-v810", "elf32-v810")
OUTPUT_ARCH(v810)
ENTRY(_start)

MEMORY
{
    wram (rw) : ORIGIN = 0x05000000, LENGTH = 64K
    rom  (rx) : ORIGIN = 0x07000000, LENGTH = 2M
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

    .rominfo 0x071FFDE0 : { KEEP(*(.rominfo)) } > rom
    .vbvectors 0x071FFE00 : { KEEP(*(.vbvectors)) } > rom

    /DISCARD/ : { *(.comment) *(.note*) }
}
