	.section .rodata
	.align	4
	.global	_level_blob
	.global	_level_blob_end
_level_blob:
	.incbin	"scene.bin"
_level_blob_end:
