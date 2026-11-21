"""Plan or archive old project ROMs using the ignored shared card inventory."""
from pathlib import Path
import argparse
import ctypes
from ctypes import wintypes
import datetime
import hashlib
import json
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]

def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()

def identify(root, device):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    serial = wintypes.DWORD()
    label, fs, guid = (ctypes.create_unicode_buffer(n) for n in (260, 32, 260))
    if not kernel.GetVolumeInformationW(str(root), label, 260, ctypes.byref(serial), None, None, fs, 32):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetVolumeNameForVolumeMountPointW(str(root), guid, 260):
        raise ctypes.WinError(ctypes.get_last_error())
    size = shutil.disk_usage(root).total
    if (serial.value != device['serial'] or fs.value.casefold() != device['filesystem'].casefold()
            or size != device['capacity_bytes']):
        raise ValueError('Card identity mismatch; no moves authorized on this volume')
    return dict(root=str(root), serial=serial.value, filesystem=fs.value, capacity_bytes=size, guid=guid.value)

def inside(root, relative):
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or path == root:
        raise ValueError('Configured path leaves the card: '+str(path))
    return path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', choices=('everdrive', 'pocket'), required=True)
    parser.add_argument('--drive', required=True, help='Current card letter, such as J:')
    parser.add_argument('--profile', type=Path, default=ROOT/'private/sd-library/current.json')
    parser.add_argument('--archive', action='store_true', help='Apply the displayed safe archive plan')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z]:[\\/]?', args.drive):
        raise ValueError('Use a local card drive letter')
    root = Path(args.drive[:2]+'\\').resolve(strict=True)
    profile = json.loads(args.profile.read_text(encoding='utf-8'))
    device = profile['devices'][args.device]
    identity = identify(root, device)
    active = inside(root, device['active_folder'])
    retained = []
    for item in device['retained']:
        if Path(item['name']).name != item['name']:
            raise ValueError('Invalid retained filename')
        file = inside(root, str(Path(device['active_folder'])/item['name']))
        if file.parent != active or not file.is_file() or file.is_symlink() or sha(file) != item['sha256']:
            raise ValueError('Retained ROM missing or mismatched: '+str(file))
        retained.append(file)
    if len(set(retained)) != 2:
        raise ValueError('Expected the agreed current and comparison pair')
    locations = {root, active, *(inside(root, x) for x in device['legacy_search_folders'])}
    moves = []
    stamp = datetime.datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')
    for folder in sorted(locations):
        for file in sorted(folder.iterdir()):
            if file.suffix.casefold() != '.gba' or not file.name.startswith(('Halo-CE-GBA-', 'HCE-PC-GBA-')):
                continue
            if file.is_symlink() or not file.is_file() or file.resolve().parent != folder:
                raise ValueError('Unexpected project entry: '+str(file))
            if file in retained:
                continue
            build = re.search(r'Build(\d+)', file.name)
            date = re.search(r'-(\d{8})-', file.name)
            if (build and int(build[1]) >= profile['latest_build_number']) or (date and date[1] > profile['latest_build_date']):
                raise ValueError('Unrecognized current/newer ROM; reconcile receipts first: '+str(file))
            stat = file.stat()
            backup = (folder/'Halo GBA Dev Backups'/('Library-'+stamp)).resolve()
            dest = (backup/file.name).resolve()
            if not backup.is_relative_to(folder) or backup == folder or dest.parent != backup or dest.exists():
                raise ValueError('Unsafe archive target')
            moves.append(dict(source=str(file), destination=str(dest), bytes=stat.st_size, mtime_ns=stat.st_mtime_ns))
    receipt = dict(device=args.device, identity=identity, active_folder=str(active),
                   retained=[str(x) for x in retained], moves=moves, applied=False,
                   saves_changed=False, other_games_changed=False, recursive=False)
    output = ROOT/'private/sd-library/receipts'/(stamp+'-'+args.device+('-archive' if args.archive else '-plan')+'.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    if args.archive:
        output.write_text(json.dumps(receipt, indent=2)+'\n')
        for item in moves:
            identify(root, device)
            source, dest = Path(item['source']).resolve(strict=True), Path(item['destination']).resolve()
            if source.parent not in locations or not dest.is_relative_to(source.parent/'Halo GBA Dev Backups') or dest.exists():
                raise ValueError('Archive containment changed')
            stat = source.stat()
            if stat.st_size != item['bytes'] or stat.st_mtime_ns != item['mtime_ns']:
                raise ValueError('Source changed after planning')
            before = sha(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            source.rename(dest)
            if sha(dest) != before:
                raise ValueError('Archived contents differ')
            item.update(applied=True, sha256=before)
            output.write_text(json.dumps(receipt, indent=2)+'\n')
        identify(root, device)
        receipt['applied'] = True
    receipt['receipt'] = str(output.relative_to(ROOT))
    output.write_text(json.dumps(receipt, indent=2)+'\n')
    print(json.dumps(receipt, indent=2))

if __name__ == '__main__':
    main()
