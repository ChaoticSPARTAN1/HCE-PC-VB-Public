"""BIOS LZ77 (0x10) streams, with VRAM-safe backreference distances."""
from collections import defaultdict, deque


def compress(data):
    data = bytes(data)
    if not 0 < len(data) < (1 << 24):
        raise ValueError('BIOS LZ77 length outside 24-bit range')
    out = bytearray([0x10]) + len(data).to_bytes(3, 'little')
    history = defaultdict(deque)
    at = 0
    while at < len(data):
        flag = len(out); out.append(0)
        for bit in range(7, -1, -1):
            if at == len(data): break
            key = data[at:at + 3]
            candidates = history[key]
            while candidates and at - candidates[0] > 4096: candidates.popleft()
            length, distance = 0, 0
            for previous in list(candidates)[-64:][::-1]:
                dist = at - previous
                if dist < 2: continue  # BIOS VRAM output is written as halfwords
                n = 0
                while n < 18 and at + n < len(data) and data[previous + n] == data[at + n]: n += 1
                if n > length: length, distance = n, dist
                if n == 18: break
            take = length if length >= 3 else 1
            if take >= 3:
                out[flag] |= 1 << bit
                ref = ((take - 3) << 12) | (distance - 1)
                out.extend(ref.to_bytes(2, 'big'))
            else: out.append(data[at])
            for i in range(take):
                row = history[data[at + i:at + i + 3]]
                while row and at + i - row[0] > 4096: row.popleft()
                row.append(at + i)
            at += take
    out.extend(bytes(-len(out) % 4))
    return bytes(out)


def decompress(data):
    if data[0] != 0x10: raise ValueError('Not a BIOS LZ77 stream')
    size = int.from_bytes(data[1:4], 'little')
    result = bytearray(); at = 4
    while len(result) < size:
        flags = data[at]; at += 1
        for bit in range(7, -1, -1):
            if len(result) == size: break
            if flags & (1 << bit):
                ref = int.from_bytes(data[at:at + 2], 'big'); at += 2
                count, distance = (ref >> 12) + 3, (ref & 4095) + 1
                if distance < 2 or distance > len(result) or len(result) + count > size:
                    raise ValueError('Invalid VRAM backreference')
                for _ in range(count): result.append(result[-distance])
            else:
                result.append(data[at]); at += 1
    return bytes(result)
