"""Reject stale PR screen-streak bakes and receipts detached from owned geometry."""
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image


def validate(baked):
    folder = Path(baked)/'weapons'
    metadata = folder/'plasma_rifle_flash_source.json'
    path = folder/'plasma_rifle_flash.png'
    meta = json.loads(metadata.read_text())
    if meta.get('renderer_revision') != 'source-registered-pr-quads-v1':
        raise ValueError('PR flash needs original registered perspective quads')
    if (not meta.get('sprite_registration_exact') or not meta.get('additive_before_reduction') or
            meta.get('radius_scale') != 1.0 or meta.get('native_coverage') != .45 or
            meta.get('screen') != [240,160] or meta.get('supersampling') != 4):
        raise ValueError('PR flash has a stale or authored scaling contract')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != meta.get('flash_png_sha256'):
        raise ValueError('PR flash receipt does not match its current PNG')
    with Image.open(path) as image:
        rgba = image.convert('RGBA')
        if image.size != (240,160) or not rgba.getbbox() or any(p[3] not in (0,255) for p in rgba.getdata()):
            raise ValueError('PR flash is not a native binary-coverage layer')
    # Re-read the user's actual effect, particle, sprite and FP marker fields.
    # This catches self-consistent receipts with altered radii/registration or
    # screen-space vertices, not merely missing/versioned receipt fields.
    bake_tools = str(Path(__file__).resolve().parent/'bake')
    if bake_tools not in sys.path:
        sys.path.insert(0,bake_tools)
    import plasma_rifle_flash
    expected = json.loads(json.dumps(plasma_rifle_flash.original_receipt()))
    actual = dict(meta)
    actual.pop('flash_png_sha256',None)
    if actual != expected:
        raise ValueError('PR flash geometry differs from current original source fields')
    if rgba.tobytes() != plasma_rifle_flash.original_image().tobytes():
        raise ValueError('PR flash pixels differ from current original registered source render')
    return dict(files={
        'weapons/plasma_rifle_flash_source.json': {'sha256':hashlib.sha256(metadata.read_bytes()).hexdigest()},
        'weapons/plasma_rifle_flash.png': {'sha256':digest,'dimensions':[240,160]},
    })
