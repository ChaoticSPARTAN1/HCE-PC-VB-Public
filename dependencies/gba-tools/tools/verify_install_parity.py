"""Compare a local installer build with a previously checked ELF and GBA ROM.

The acceptance check compares every ROM byte. The only optional exception is
the GBA cartridge title and its header checksum. ELF object and PCM comparisons
explain failures; relocation diagnostics cannot turn a changed ROM into a pass.
No reference game data or expected asset hashes are embedded in this tool.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import struct


def sha(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Symbol:
    name: str
    address: int
    size: int
    kind: int
    section: int
    owner: str


class ELF:
    """Small, bounds-checked reader for the project's linked ARM ELF32 files."""
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        if len(self.data) < 52 or self.data[:7] != b'\x7fELF\x01\x01\x01':
            raise ValueError('Expected a little-endian ELF32 file')
        header = struct.unpack_from('<16sHHIIIIIHHHHHH', self.data)
        if header[2] != 40 or header[11] != 40:
            raise ValueError('Expected the ARM ELF32 section format')
        self.segments = []
        if header[10] and header[9] != 32:
            raise ValueError('Invalid ELF32 program-header size')
        for i in range(header[10]):
            self.segments.append(struct.unpack('<8I', self.read(header[5] + i * 32, 32)))
        self.sections = []
        for i in range(header[12]):
            raw = self.read(header[6] + i * header[11], 40)
            self.sections.append(struct.unpack('<10I', raw))
        if header[13] >= len(self.sections):
            raise ValueError('Invalid section string table')
        section_names = self.section_bytes(header[13])
        self.section_names = [self.string(section_names, s[0]) for s in self.sections]
        self.symbols = []
        for section in self.sections:
            if section[1] != 2:
                continue
            if section[9] != 16 or section[6] >= len(self.sections):
                raise ValueError('Invalid symbol table')
            names = self.section_bytes(section[6])
            owner = ''
            for at in range(section[4], section[4] + section[5], 16):
                no, address, size, info, _, index = struct.unpack('<IIIBBH', self.read(at, 16))
                name = self.string(names, no)
                kind = info & 15
                if kind == 4:
                    owner = name
                if name and index < len(self.sections):
                    self.symbols.append(Symbol(name, address, size, kind, index,
                                               owner if info >> 4 == 0 else ''))
        self.by_name = defaultdict(list)
        for symbol in self.symbols:
            self.by_name[symbol.name].append(symbol)

    def read(self, offset, size):
        if offset < 0 or size < 0 or offset + size > len(self.data):
            raise ValueError('ELF data extends outside the file')
        return self.data[offset:offset + size]

    @staticmethod
    def string(table, offset):
        if offset >= len(table):
            raise ValueError('Invalid ELF string offset')
        end = table.find(b'\0', offset)
        if end < 0:
            raise ValueError('Unterminated ELF string')
        return table[offset:end].decode('utf-8', errors='strict')

    def section_bytes(self, index):
        section = self.sections[index]
        if section[1] == 8:
            raise ValueError('NOBITS section has no file payload')
        return self.read(section[4], section[5])

    def readonly(self, symbol):
        section = self.sections[symbol.section]
        return bool(section[2] & 2) and not section[2] & 1 and section[1] != 8

    def payload(self, symbol, size=None):
        section = self.sections[symbol.section]
        length = symbol.size if size is None else size
        offset = symbol.address - section[3]
        if offset < 0 or offset + length > section[5]:
            raise ValueError('Symbol outside its section: ' + symbol.name)
        return self.read(section[4] + offset, length)

    def unique(self, name):
        symbols = self.by_name.get(name, [])
        if len(symbols) != 1:
            raise ValueError('Expected exactly one ELF symbol: ' + name)
        return symbols[0]

    def pcm(self, name):
        """Bound un-sized incbin labels from the actual compiled sample tables.

        SFX v1 stores 4-byte-aligned samples and a final 256-byte safety pad.
        Music stores four contiguous pieces and four 224-sample safety blocks.
        No newly generated JSON report supplies the checked payload extent.
        """
        symbol = self.unique(name)
        if not self.readonly(symbol):
            raise ValueError('PCM label is not in read-only ROM: ' + name)
        first, lengths = ('sfx_start', 'sfx_len') if name == 'sfx_pcm' else ('music_piece_start', 'music_piece_len')
        starts, lens = self.uint_array(first), self.uint_array(lengths)
        if len(starts) != len(lens) or not starts:
            raise ValueError('Invalid compiled sample range tables')
        size = max(start + length for start, length in zip(starts, lens))
        if name == 'sfx_pcm':
            size = (size + 3) // 4 * 4 + 256
        elif name == 'music_pcm':
            size += 224 * 4
        else:
            raise ValueError('Unsupported PCM format: ' + name)
        if not size:
            raise ValueError('Empty PCM extent: ' + name)
        return self.payload(symbol, size)

    def uint_array(self, name):
        symbols = self.by_name.get(name, [])
        data = {self.payload(s) for s in symbols if s.kind == 1 and self.readonly(s)}
        if len(data) != 1:
            raise ValueError('Missing or inconsistent compiled sample table: ' + name)
        raw = data.pop()
        if len(raw) % 4:
            raise ValueError('Invalid compiled sample table width')
        return struct.unpack('<%dI' % (len(raw) // 4), raw)

    def rom_offset(self, symbol):
        """Use the linker's load address for IWRAM-initialized objects too."""
        for kind, _, vaddr, paddr, filesz, _, _, _ in self.segments:
            if kind == 1 and vaddr <= symbol.address and symbol.address + symbol.size <= vaddr + filesz:
                address = paddr + symbol.address - vaddr
                if 0x08000000 <= address < 0x0a000000:
                    return address - 0x08000000
        raise ValueError('No ROM load address for object: ' + symbol.name)

    def pointer_identity(self, address):
        """Resolve only fields already known to be pointers by the ABI schema."""
        if address == 0:
            return ('null',)
        exact = [s for s in self.symbols if s.address == address and s.name
                 and not s.name.startswith('$') and s.kind in (0, 1, 2)]
        if exact:
            # Global aliases are stable even when local compiler labels change.
            return ('symbol', sorted((s.name, s.owner) for s in exact)[0], 0)
        inside = [s for s in self.symbols if s.size and s.kind in (1, 2)
                  and s.address <= address < s.address + s.size]
        if inside:
            symbol = min(inside, key=lambda s: (s.size, s.name, s.owner))
            return ('symbol', (symbol.name, symbol.owner), address - symbol.address)
        # Map descriptors contain literal cook keys, whose string literals can
        # be pooled without a symbol. Only known pointer fields reach this path.
        for i, section in enumerate(self.sections):
            if section[1] == 8 or not section[2] & 2 or section[2] & 1:
                continue
            if section[3] <= address < section[3] + section[5]:
                offset = address - section[3]
                data = self.section_bytes(i)[offset:offset + 1024]
                end = data.find(b'\0')
                if end >= 0 and all(32 <= c < 127 for c in data[:end]):
                    return ('literal', data[:end].decode('ascii'))
        raise ValueError('Unresolved typed pointer: 0x%08x' % address)


# Explicit ARM EABI layouts, not guessed address-looking pixel/audio words.
# A schema is used only at the exact supported object size/stride.
MAP_POINTERS = (0, 4, 8, 12, 16, 28, 32, 36, 44, 56, 64, 72, 80, 84,
                88, 92, 100, 104, 108, 120, 128, 136, 140, 156, 168, 172,
                176, 184, 192, 200, 204, 208, 216, 220, 224, 228, 232,
                240, 248, 256, 260, 264)
MAP_KEYS = ('beavercreek hangemhigh chillout prisoner wizard damnation bloodgulch '
            'sidewinder ratrace carousel longest putput boardingaction dangercanyon '
            'icefields timberland gephyrophobia deathisland infinity').split()
POINTER_ARRAYS = {'map_table', 'veh_atlas', 'veh_atlas_high', 'veh_atlas_medium',
                  'veh_places', 'veh_sph', 'vm_pals', 'vm_cells', 'vm_tiles'}


def pointer_offsets(symbol):
    if symbol.name in {'map_' + key for key in MAP_KEYS}:
        if symbol.size != 268:
            raise ValueError('Unsupported MapDesc ABI size')
        return MAP_POINTERS
    if symbol.name in POINTER_ARRAYS:
        if symbol.size % 4:
            raise ValueError('Unaligned pointer array')
        return range(0, symbol.size, 4)
    if symbol.name in ('veh_mesh', 'veh_mesh_high', 'veh_mesh_medium', 'veh_far'):
        if symbol.size % 28:
            raise ValueError('Unsupported VehMesh ABI size')
        return [i + j for i in range(0, symbol.size, 28) for j in (0, 4)]
    if symbol.name == 'veh_sprite':
        if symbol.size % 28:
            raise ValueError('Unsupported VehSprite ABI size')
        return [i + j for i in range(0, symbol.size, 28) for j in (0, 4, 8, 12, 16, 20)]
    if re.fullmatch(r'vs_[a-z0-9_]+_cells', symbol.name):
        if symbol.size % 16:
            raise ValueError('Unsupported VehSpriteCell ABI size')
        return range(0, symbol.size, 16)
    return ()


def object_fingerprint(elf, symbol, normalize=False):
    data = bytearray(elf.payload(symbol))
    pointers = []
    if normalize:
        for offset in pointer_offsets(symbol):
            address = struct.unpack_from('<I', data, offset)[0]
            pointers.append((offset, elf.pointer_identity(address)))
            data[offset:offset + 4] = b'\0' * 4
    return (len(data), sha(data), json.dumps(pointers, separators=(',', ':')))


def compare_objects(reference, candidate):
    def collect(elf):
        found = defaultdict(list)
        for symbol in elf.symbols:
            if symbol.kind == 1 and symbol.size and elf.readonly(symbol):
                found[(symbol.name, symbol.owner)].append(symbol)
        return found
    left, right = collect(reference), collect(candidate)
    differences = []
    exact_count = normalized_count = byte_count = 0
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key, []), right.get(key, [])
        raw_a = Counter(object_fingerprint(reference, s) for s in a)
        raw_b = Counter(object_fingerprint(candidate, s) for s in b)
        byte_count += sum(s.size for s in a)
        if raw_a == raw_b:
            exact_count += len(a)
            continue
        row = dict(symbol=key[0], owner=key[1], reference_sizes=[s.size for s in a],
                   candidate_sizes=[s.size for s in b])
        try:
            normalized_a = Counter(object_fingerprint(reference, s, True) for s in a)
            normalized_b = Counter(object_fingerprint(candidate, s, True) for s in b)
            row['typed_pointer_relocation_only'] = bool(a and b and normalized_a == normalized_b)
        except ValueError as error:
            row['typed_pointer_relocation_only'] = False
            row['normalization_error'] = str(error)
        if row['typed_pointer_relocation_only']:
            normalized_count += len(a)
        row['reference_sha256'] = [sha(reference.payload(s)) for s in a]
        row['candidate_sha256'] = [sha(candidate.payload(s)) for s in b]
        differences.append(row)
    return dict(reference_objects=sum(map(len, left.values())),
                candidate_objects=sum(map(len, right.values())), reference_object_bytes=byte_count,
                byte_exact_objects=exact_count, typed_pointer_relocated_objects=normalized_count,
                differences=differences,
                unknown_or_changed_objects=sum(not r['typed_pointer_relocation_only'] for r in differences))


def changed_ranges(a, b, ignored=()):
    if a == b:
        return 0, []
    ignored = set(ignored)
    ranges = []
    start = None
    count = 0
    for block in range(0, max(len(a), len(b)), 65536):
        end = min(block + 65536, max(len(a), len(b)))
        if a[block:end] == b[block:end]:
            if start is not None:
                ranges.append([start, block])
                start = None
            continue
        for i in range(block, end):
            different = i not in ignored and (i >= len(a) or i >= len(b) or a[i] != b[i])
            if different:
                count += 1
                if start is None:
                    start = i
            elif start is not None:
                ranges.append([start, i])
                start = None
    if start is not None:
        ranges.append([start, max(len(a), len(b))])
    return count, ranges


def one_file(folder, suffix):
    files = sorted(Path(folder).glob('*' + suffix))
    if len(files) != 1:
        raise ValueError('Expected one %s file in %s' % (suffix, folder))
    return files[0]


def header_checksum_valid(rom):
    return len(rom) >= 0xC0 and rom[0xBD] == (-sum(rom[0xA0:0xBD]) - 0x19) & 255


def load_segments_match(elf, rom):
    rows = []
    for kind, file_offset, _, load_address, size, _, _, _ in elf.segments:
        if kind != 1 or not size or not 0x08000000 <= load_address < 0x0A000000:
            continue
        offset = load_address - 0x08000000
        expected = elf.read(file_offset, size)
        actual = rom[offset:offset + size]
        # gbafix fills the standard cartridge header after objcopy. Only this
        # consistency check excludes that header; ROM-to-ROM acceptance above
        # still checks it except for the optional exact title/checksum fields.
        excluded = range(max(0, 4 - offset), max(0, min(size, 0xC0 - offset)))
        count, ranges = changed_ranges(expected, actual, excluded)
        rows.append(dict(rom_offset=offset, bytes=size, mismatch_bytes=count,
                         mismatch_ranges=ranges[:40]))
    if not rows:
        raise ValueError('ELF has no ROM load segments')
    return rows


def verify(reference_folder, candidate_folder, allow_header_title=False):
    ref_elf, candidate_elf = one_file(reference_folder, '.elf'), one_file(candidate_folder, '.elf')
    ref_rom, candidate_rom = one_file(reference_folder, '.gba'), one_file(candidate_folder, '.gba')
    a, b = ref_rom.read_bytes(), candidate_rom.read_bytes()
    left, right = ELF(ref_elf), ELF(candidate_elf)
    ignored = list(range(0xA0, 0xAC)) + [0xBD] if allow_header_title else []
    count, ranges = changed_ranges(a, b, ignored)
    pcm = {}
    for name in ('sfx_pcm', 'music_pcm'):
        source, fresh = left.pcm(name), right.pcm(name)
        pcm[name] = dict(reference_bytes=len(source), candidate_bytes=len(fresh),
                         reference_sha256=sha(source), candidate_sha256=sha(fresh), equal=source == fresh)
    objects = compare_objects(left, right)
    # A matching ROM with a different ELF is insufficient: the symbol payloads
    # used for the diagnostic must actually be the bytes in each corresponding ROM.
    consistency = []
    for elf, rom in ((left, a), (right, b)):
        problems = []
        for symbol in elf.symbols:
            if symbol.kind != 1 or not symbol.size or not elf.readonly(symbol):
                continue
            offset = elf.rom_offset(symbol)
            if offset < 0 or rom[offset:offset + symbol.size] != elf.payload(symbol):
                problems.append(symbol.name)
        for name in pcm:
            symbol = elf.unique(name)
            data = elf.pcm(name)
            offset = elf.rom_offset(symbol)
            if offset < 0 or rom[offset:offset + len(data)] != data:
                problems.append(name)
        consistency.append(dict(elf_sha256=sha(elf.data), mismatch_symbols=problems,
                                load_segments=load_segments_match(elf, rom)))
    return dict(schema='hce-gba-local-install-parity-v1',
                reference=dict(elf=str(ref_elf), rom=str(ref_rom), rom_sha256=sha(a), bytes=len(a)),
                candidate=dict(elf=str(candidate_elf), rom=str(candidate_rom), rom_sha256=sha(b), bytes=len(b)),
                acceptance='All ROM bytes equal, with only the explicitly selected cartridge-title/checksum exception',
                header_title_exception=allow_header_title,
                header_checksums_valid=dict(reference=header_checksum_valid(a), candidate=header_checksum_valid(b)),
                header_title_bytes=dict(reference=a[0xA0:0xAC].hex(), candidate=b[0xA0:0xAC].hex()),
                changed_nonexcepted_bytes=count, changed_nonexcepted_ranges=ranges,
                pcm=pcm, readonly_objects=objects, elf_rom_consistency=consistency,
                ok=count == 0 and all(v['equal'] for v in pcm.values())
                   and not objects['unknown_or_changed_objects']
                   and header_checksum_valid(a) and header_checksum_valid(b)
                   and all(not c['mismatch_symbols'] and not any(s['mismatch_bytes'] for s in c['load_segments'])
                           for c in consistency))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--reference', required=True, type=Path, help='Local checked build folder with one ELF and one GBA ROM')
    ap.add_argument('--candidate', required=True, type=Path, help='Fresh installer build folder with one ELF and one GBA ROM')
    ap.add_argument('--allow-header-title', action='store_true', help='Allow only GBA cartridge title and header checksum bytes to differ')
    ap.add_argument('--report', type=Path, help='Write a local JSON report; contains hashes, not game payloads')
    args = ap.parse_args(argv)
    result = verify(args.reference, args.candidate, args.allow_header_title)
    rendered = json.dumps(result, indent=2) + '\n'
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered, encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('schema', 'ok', 'changed_nonexcepted_bytes')}, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
