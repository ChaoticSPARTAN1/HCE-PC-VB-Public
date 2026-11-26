/* Virtual Boy startup and interrupt vectors. */
	.section .text
	.global	_start
_start:
	movhi	hi(0x02000024), r0, r6	/* WCR: one ROM wait state */
	movea	lo(0x02000024), r6, r6
	mov	1, r7
	st.b	r7, 0[r6]

	mov	2, r1			/* instruction cache on */
	ldsr	r1, chcw

	movhi	hi(__stack), r0, sp
	movea	lo(__stack), sp, sp
	movhi	hi(__gp), r0, gp
	movea	lo(__gp), gp, gp
	movhi	hi(__tp), r0, tp
	movea	lo(__tp), tp, tp

	movhi	hi(__data_lma), r0, r6	/* copy initialised data to WRAM */
	movea	lo(__data_lma), r6, r6
	movhi	hi(__data_start), r0, r7
	movea	lo(__data_start), r7, r7
	movhi	hi(__data_end), r0, r8
	movea	lo(__data_end), r8, r8
1:	cmp	r8, r7
	bge	2f
	ld.w	0[r6], r9
	st.w	r9, 0[r7]
	add	4, r6
	add	4, r7
	br	1b

2:	movhi	hi(__bss_start), r0, r6	/* clear bss */
	movea	lo(__bss_start), r6, r6
	movhi	hi(__bss_end), r0, r7
	movea	lo(__bss_end), r7, r7
3:	cmp	r7, r6
	bge	4f
	st.w	r0, 0[r6]
	add	4, r6
	br	3b

4:	jal	_main
5:	halt
	br	5b

	.section .vbvectors, "ax"
	.weak	_plat_music_interrupt
	.weak	_plat_pad_interrupt
	reti				/* 0xFE00: INTKEY */
	.fill	0x0E
	jr	_plat_music_interrupt	/* 0xFE10: INTTIM */
	.fill	0x0C
	reti				/* 0xFE20: INTPAK */
	.fill	0x0E
	reti				/* 0xFE30: INTCOM */
	.fill	0x0E
	jr	_plat_pad_interrupt	/* 0xFE40: INTVPU */
	.fill	0x1AC
	movhi	hi(_start), r0, r1	/* reset vector at 0xFFFFFFF0 */
	movea	lo(_start), r1, r1
	jmp	[r1]
	.fill	6
