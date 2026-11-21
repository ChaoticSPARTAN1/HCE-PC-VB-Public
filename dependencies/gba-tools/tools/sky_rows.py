"""Lossless whole-row dictionary for 16-bit, doubled-index sky panoramas.

Row pixels stay contiguous, preserving the renderer's existing DMA/span path.
The optional 16-bit row IDs are used only when they reduce the total ROM size.
"""

def pack(data,width,height):
    if type(width) is not int or type(height) is not int or not 0<width<=65535 or not 0<height<=65535:
        raise ValueError('Invalid sky dimensions')
    words=list(data)
    if len(words)!=width*height or any(type(word) is not int or not 0<=word<=65535 for word in words):
        raise ValueError('Sky dimensions or 16-bit pixels do not match')
    dictionary={};ids=[]
    for start in range(0,len(words),width):
        row=tuple(words[start:start+width])
        ids.append(dictionary.setdefault(row,len(dictionary)))
    raw_bytes=len(words)*2
    encoded=[word for row in dictionary for word in row]
    packed_bytes=len(encoded)*2+len(ids)*2
    if len(dictionary)>65536 or packed_bytes>=raw_bytes:
        return dict(codec='raw',words=words,rows=None,raw_bytes=raw_bytes,packed_bytes=raw_bytes,
                    unique_rows=len(dictionary),round_trip=True)
    decoded=[word for row in ids for word in encoded[row*width:(row+1)*width]]
    if decoded!=words:
        raise ValueError('Sky row dictionary did not round-trip')
    return dict(codec='row16',words=encoded,rows=ids,raw_bytes=raw_bytes,packed_bytes=packed_bytes,
                unique_rows=len(dictionary),round_trip=True)
