"""Fail closed on stale first-person material and native color cache entries."""
import hashlib
import json
import math
import re
from pathlib import Path

from PIL import Image

REVISION = 'visible-source-material-colors-v1'
PROOF = 'visible-source-material-proof-v1'
TEAM = {(255, 0, 255), (192, 0, 192), (128, 0, 128)}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate(baked, weapon):
    if weapon not in ('plasma_pistol', 'needler'):
        raise ValueError('Unknown source material color contract')
    folder = Path(baked) / 'weapons'
    meta_path = folder / (weapon + '_source.json')
    meta = json.loads(meta_path.read_text())
    if meta.get('color_palette_revision') != REVISION:
        raise ValueError('Stale first-person source material colors: ' + weapon)
    if meta.get('source_color_role_revision')!='owned-body-blue-and-emission-v2':
        raise ValueError('Stale body-blue/emission color roles: '+weapon)
    sources = meta.get('source_reflections', [])
    if not sources:
        raise ValueError('Missing owned first-person reflection provenance: ' + weapon)
    by_shader = {}
    for source in sources:
        if (source.get('revision') != 'owned-fp-cubemap-v1' or
                source.get('authored_color_gain') is not False or not source.get('shader')):
            raise ValueError('Unsupported first-person reflection recipe: ' + weapon)
        for key in ('perpendicular_tint', 'parallel_tint'):
            if (len(source.get(key, [])) != 3 or any(not isinstance(v, (int, float)) or not math.isfinite(v)
                    or not 0 <= v <= 1 for v in source[key])):
                raise ValueError('Invalid source reflection tint: ' + weapon)
        for key in ('perpendicular_brightness', 'parallel_brightness'):
            value = source.get(key)
            if not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
                raise ValueError('Invalid source reflection brightness: ' + weapon)
        cube = source.get('cube', {})
        hashes = cube.get('decoded_faces_sha256', [])
        dimensions = cube.get('dimensions', [])
        decoded = cube.get('decoded_face_dimensions', [])
        if (cube.get('face_order') != ['+X', '-X', '+Y', '-Y', '+Z', '-Z'] or
                len(hashes) != 6 or any(not isinstance(h,str) or not re.fullmatch('[0-9a-f]{64}',h) for h in hashes) or
                not cube.get('bitmap') or not re.fullmatch('[0-9a-f]{64}',cube.get('source_bytes_sha256',''))):
            raise ValueError('Missing six-face source cubemap provenance: ' + weapon)
        if (len(dimensions) != 2 or any(type(v) is not int or not 0 < v <= 4096 for v in dimensions) or
                dimensions[0] != dimensions[1] or dimensions[0] & (dimensions[0] - 1) or
                len(decoded) != 2 or any(type(v) is not int or not 0 < v <= dimensions[0] for v in decoded) or
                decoded[0] != decoded[1] or type(cube.get('face_stride')) is not int or
                cube['face_stride'] <= 0 or cube['face_stride'] % 128 or
                type(cube.get('native_face_bytes')) is not int or
                not 0 < cube['native_face_bytes'] <= cube['face_stride'] or
                cube.get('storage') != 'Xbox separate face mip chains, 128-byte aligned'):
            raise ValueError('Invalid source cubemap storage contract: ' + weapon)
        by_shader[source['shader']] = source
    proof = meta.get('source_palette_proof', {})
    if proof.get('schema') != PROOF:
        raise ValueError('Missing current source material color proof: ' + weapon)
    files = [meta_path, folder / (weapon + '.png')]
    for field in ('source_image_file', 'source_mask_file'):
        file = proof.get(field, '')
        if not file or Path(file).name != file:
            raise ValueError('Invalid source material proof filename: ' + weapon)
        files.append(folder / file)
        if sha(files[-1]) != proof.get(field.replace('_file', '_file_sha256')):
            raise ValueError('Source material proof pixels changed: ' + weapon)
    if sha(files[1]) != proof.get('idle_file_sha256') or meta.get('outputs_sha256', {}).get(weapon + '.png') != sha(files[1]):
        raise ValueError('Source color proof is not bound to the current idle image: ' + weapon)
    with Image.open(files[1]) as a, Image.open(files[2]) as b, Image.open(files[3]) as c:
        idle, raw, mask = a.convert('RGBA'), b.convert('RGBA'), c.convert('L')
    if idle.size != (240, 160) or raw.size != idle.size or mask.size != idle.size:
        raise ValueError('Source material color proof dimensions changed: ' + weapon)
    raw_hash = hashlib.sha256(raw.tobytes()).hexdigest()
    if raw_hash != proof.get('source_image_rgba_sha256') or hashlib.sha256(mask.tobytes()).hexdigest() != proof.get('source_mask_pixels_sha256'):
        raise ValueError('Source material proof payload does not match its receipt: ' + weapon)
    if weapon=='needler':
        import sys
        bake_tools=str(Path(__file__).resolve().parent/'bake')
        if bake_tools not in sys.path:sys.path.insert(0,bake_tools)
        import needler_source,common
        expected=needler_source.glow_source(common.weapon_cache('needler'))
        if meta.get('source_emissive')!=[expected]:raise ValueError('Needler emission source changed or missing')
        by_shader[expected['shader']]=dict(perpendicular_tint=expected['emission_hue'])
    anchors = meta.get('source_color_anchors', [])
    roles={'base-blue','base-cyan'} if weapon=='plasma_pistol' else {'reflection-body','source-emission'}
    if len(anchors)!=2 or {row.get('color_role') for row in anchors}!=roles:
        raise ValueError('Missing source-native body color representative: ' + weapon)
    for row in anchors:
        rgb = row.get('rgb', [])
        position = row.get('source_pixel', [])
        source = by_shader.get(row.get('shader'))
        if (len(rgb) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in rgb) or
                tuple(rgb) in TEAM or len(position) != 2 or any(type(v) is not int for v in position) or
                not 0 <= position[0] < 240 or not 0 <= position[1] < 160 or source is None or
                row.get('source_emission_hue' if row.get('color_role')=='source-emission' else 'source_perpendicular_tint') != source['perpendicular_tint'] or
                row.get('source_image_rgba_sha256') != raw_hash or row.get('eligible_source_pixels', 0) <= 0):
            raise ValueError('Invalid source body color representative: ' + weapon)
        at = tuple(position)
        if mask.getpixel(at) != 255 or raw.getpixel(at) != tuple(rgb) + (255,) or idle.getpixel(at) != tuple(rgb) + (255,):
            raise ValueError('Source body color is absent, occluded or substituted: ' + weapon)
        tint = source['perpendicular_tint']
        lo, hi = min(tint), max(tint)
        major = [i for i, value in enumerate(tint) if value >= hi - (hi - lo) * .2]
        minor = [i for i in range(3) if i not in major]
        native = [value >> 3 for value in rgb]
        role=row['color_role']
        if role=='base-blue':valid=native[2]>native[0] and native[2]>native[1]
        elif role=='base-cyan':valid=native[2]>=native[1] and native[1]>native[0]
        else:valid=bool(minor and min(native[i] for i in major)>max(native[i] for i in minor))
        if not valid:
            raise ValueError('Source body hue would be lost in native color precision: ' + weapon)
    melee=json.loads((folder/'melee.json').read_text())['weapons'][weapon]
    if melee.get('source_color_role_revision')!='owned-body-blue-and-emission-v2':
        raise ValueError('Stale source-colored melee poses: '+weapon)
    if weapon=='needler' and melee.get('source_emissive')!=meta['source_emissive']:
        raise ValueError('Needler melee still has old grayscale emission')
    for name,digest in melee.get('outputs_sha256',{}).items():
        if Path(name).name!=name or sha(folder/name)!=digest:raise ValueError('Stale colored melee frame: '+name)
    return dict(files={path.relative_to(Path(baked)).as_posix(): {'sha256': sha(path)} for path in files},
                anchors=anchors, schema=PROOF)
