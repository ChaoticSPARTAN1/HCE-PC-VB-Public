"""Lossless, per-map dictionary for repeated 32-bit visibility words."""

def pack_rows(rows):
    words=[word for row in rows for word in row]
    dictionary={};codes=[]
    for word in words:
        codes.append(dictionary.setdefault(word,len(dictionary)))
    raw_bytes=4*len(words)
    packed_bytes=4*len(dictionary)+2*len(codes)
    if len(dictionary)>65536 or packed_bytes>=raw_bytes:
        return dict(codec='raw',words=words,codes=None,raw_bytes=raw_bytes,
                    packed_bytes=raw_bytes,round_trip=True)
    values=list(dictionary)
    if any(values[code]!=word for code,word in zip(codes,words)):
        raise ValueError('Visibility word dictionary did not round-trip')
    return dict(codec='word16',words=values,codes=codes,raw_bytes=raw_bytes,
                packed_bytes=packed_bytes,round_trip=True)
