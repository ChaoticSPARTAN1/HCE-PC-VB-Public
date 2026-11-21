"""Bind pink Needler FX to original ARGB channels and additive contrail hue."""
import hashlib,json,sys
from pathlib import Path
from PIL import Image


def validate(baked):
    bake_tools=str(Path(__file__).resolve().parent/'bake')
    if bake_tools not in sys.path:sys.path.insert(0,bake_tools)
    import common,needler_source
    cache=common.weapon_cache('needler');base=Path(baked)
    meta=base/'sprites/supercombine.json';png=base/'sprites/supercombine.png';streak=base/'sprites/streaks.json'
    data=json.loads(meta.read_text());expected=needler_source.effect_colors(cache)
    if data.get('source_colors')!=expected or hashlib.sha256(png.read_bytes()).hexdigest()!=data.get('png_sha256'):
        raise ValueError('Needler burst requires original ARGB RGB channels1..3 and its current image')
    if data['sources']['super_detonation']['particle_system']['state_colors']!=[row['rgb'][0] for row in expected['states']]:
        raise ValueError('Needler burst still uses stale alpha-as-red state colors')
    with Image.open(png) as image:
        image=image.convert('RGBA')
        if image.size!=(256,48):raise ValueError('Needler FX dimensions changed')
        for frame in range(8):
            colors=image.crop((frame*32,0,(frame+1)*32,32)).getdata()
            if not any(p[3] and p[0]>=100 and p[2]>=100 and p[1]*2<min(p[0],p[2]) for p in colors):
                raise ValueError('Original pink burst hue lost in frame '+str(frame))
    row=json.loads(streak.read_text())['streaks']['needle']
    hue=needler_source.glow_source(cache)['emission_hue'];head=[round(c*255) for c in hue]
    if row.get('source_color_revision')!='owned-needle-contrail-rgb-v1' or row.get('head')!=head:
        raise ValueError('Needle projectile head does not use its original additive contrail hue')
    return dict(files={path.relative_to(base).as_posix():{'sha256':hashlib.sha256(path.read_bytes()).hexdigest()} for path in (meta,png,streak)})
