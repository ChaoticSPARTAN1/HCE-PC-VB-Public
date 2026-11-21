"""Lossless trimmed sprite-row dictionary, shared across player sheets."""


class RowDictionary:
    def __init__(self):
        self.rows = []
        self.indices = {}
        self.data = bytearray()
        self.references = []
        self.frames = {}
        self.header_bytes = 0
        self.raw_bytes = 0
        self.reference_bytes = 0

    def pack(self, data, width, height):
        if width != 768 or len(data) != width * height:
            raise ValueError('Player sheet must have eight 96-pixel columns')
        headers = []
        for pose in range(height // 96):
            for facing in range(8):
                rows = [bytes(data[(pose * 96 + y) * width + facing * 96:
                                   (pose * 96 + y) * width + (facing + 1) * 96]) for y in range(96)]
                first = next((y for y, row in enumerate(rows) if any(row)), 96)
                last = next((y + 1 for y in range(95, -1, -1) if any(rows[y])), first)
                frame_refs = []
                for row in rows[first:last]:
                    if row not in self.indices:
                        start = next((i for i, value in enumerate(row) if value), 96)
                        end = next((i + 1 for i in range(95, -1, -1) if row[i]), start)
                        self.indices[row] = len(self.data)
                        self.data.extend((start, end))
                        self.data.extend(row[start:end])
                        self.rows.append(row)
                    offset = self.indices[row]
                    start, end = self.data[offset:offset + 2]
                    decoded = bytes(start) + self.data[offset + 2:offset + 2 + end - start] + bytes(96 - end)
                    if decoded != row:
                        raise ValueError('Player row round-trip mismatch')
                    frame_refs.append(offset)
                key = tuple(frame_refs)
                if key not in self.frames:
                    self.frames[key] = len(self.references)
                    self.references.extend(frame_refs)
                headers.extend([self.frames[key], first | (last << 8)])
                if any(any(row) for row in rows[:first] + rows[last:]):
                    raise ValueError('Player frame margin round-trip mismatch')
        self.raw_bytes += len(data)
        self.header_bytes += len(headers) * 4
        self.reference_bytes = len(self.references) * 3 + self.header_bytes
        return headers

    def pixels(self):
        return bytes(self.data)

    def packed_references(self):
        """Exact little-endian U24 byte offsets; frame headers keep logical indices."""
        packed = bytearray()
        for offset in self.references:
            if not 0 <= offset < (1 << 24) or offset + 2 > len(self.data):
                raise ValueError('Player row offset cannot be encoded losslessly')
            packed.extend(offset.to_bytes(3, 'little'))
        if any(int.from_bytes(packed[i*3:i*3+3], 'little') != offset
               for i, offset in enumerate(self.references)):
            raise ValueError('Player reference U24 round-trip mismatch')
        return bytes(packed)
