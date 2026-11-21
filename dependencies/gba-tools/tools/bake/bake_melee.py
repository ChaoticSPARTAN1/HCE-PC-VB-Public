"""First-person melee frames: 4 frames of each weapon's fp 'first-person melee' clip
(a base clip in all ten graphs) rendered at the game's 240x160 framing with the
owned first-person hands; no muzzle flash. Writes weapons/<name>_melee_<k>.png and
weapons/melee.json.
"""
import json
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import halo, pixel  # noqa: E402
import bake_viewmodels as bv  # noqa: E402
import fp_hands  # noqa: E402
from common import WEAPONS, weapon_cache, weapon_fp, out_path, Timer  # noqa: E402

PHASES = (0.15, 0.35, 0.55, 0.80)
KEYS = [(255, 0, 255), (192, 0, 192), (128, 0, 128)]


def hands_have_keys():
    return True  # Source shader change-color mask supplies the armor keys.


def posed(cache, mt, graph, parts, clip, index):
    """Source weapon and source hands driven by the same animation graph."""
    out = halo.skin_parts(parts, halo.posed_matrices(cache, mt, graph, clip, index))
    out += fp_hands.build_hands(cache, graph, clip, index)
    return out


def bake_weapon(asset, stem):
    cache = weapon_cache(stem)
    wt, mt, graph = weapon_fp(cache, stem)
    parts = cache.model(mt.name, material_reader=bv.fp_material_reader)
    clip = cache.clip(graph, 'first-person melee')
    kind = 'overlay' if isinstance(clip, halo.Overlay) else 'base'
    if kind == 'overlay':
        idle = cache.clip(graph, 'first-person idle')
    frames = [min(clip.count - 1, int(round(clip.count * p))) for p in PHASES]
    images, key_maps, names = [], [], []
    for k, index in enumerate(frames):
        if kind == 'overlay':
            scene = halo.skin_parts(parts, halo.posed_matrices(cache, mt, graph, idle, 0, overlays=[(clip, index)]))
            scene += fp_hands.build_hands(cache, graph, idle, 0, overlays=[(clip, index)])
        else:
            scene = posed(cache, mt, graph, parts, clip, index)
        bv.set_view_stem(stem)
        cam, frame = bv.render_screen(scene)
        im, km = pixel.downsample(frame, bv.SS, threshold=0.45, edge_darken=0.2)
        images.append(im)
        key_maps.append(km)
        names.append('weapons/%s_melee_%d.png' % (asset, k))
    keyed = hands_have_keys() and any(any(km) for km in key_maps)
    if keyed:
        pal = pixel.build_palette(images, 15, KEYS, key_maps)
        quantised = [pixel.apply_palette(im, pal, km) for im, km in zip(images, key_maps)]
    else:
        quantised, pal = pixel.quantise(images, 15)
    for im, name in zip(quantised, names):
        pixel.save(im, out_path(name))
    mask_receipts={}
    for im,source_image,keys,name in zip(quantised,images,key_maps,names):
        source_mask=bytes(bool(k and p[3]) for k,p in zip(keys,source_image.getdata()))
        output_mask=bytes(bool(p[3] and p[:3] in KEYS) for p in im.getdata())
        if source_mask!=output_mask:raise ValueError('Melee armor mask changed: '+name)
        mask_receipts[Path(name).name]=hashlib.sha256(source_mask).hexdigest()
    union = set()
    for im in quantised:
        union |= pixel.opaque_colours(im)
    return dict(clip='first-person melee', kind=kind, frame_count=clip.count, frames_used=frames,
                view_offset=bv.VIEW_OFFSET.get(stem), files=[n.split('/')[-1] for n in names], ticks_per_frame=[max(1, round((b - a))) for a, b in zip([0] + frames[:-1], frames)],
                clip_ticks=clip.count, colours=len(union), team_keys=keyed, source=cache.name,
                hands=fp_hands.receipt(cache),armor_mask_exact=True,source_armor_masks_sha256=mask_receipts,
                source_emissive=[p['material']['emissive_source'] for p in parts if p['material'].get('emissive_source')],
                source_color_role_revision='owned-body-blue-and-emission-v2' if stem in ('plasma pistol','needler') else None,
                outputs_sha256={Path(name).name:hashlib.sha256(out_path(name).read_bytes()).hexdigest() for name in names})


def main(only=None):
    report = {}
    selected = set(only or ())
    names = {asset for asset, _ in WEAPONS}
    if selected - names:
        raise ValueError('Unknown first-person melee weapon: ' + ', '.join(sorted(selected - names)))
    if selected and selected != names:
        manifest = out_path('weapons/melee.json')
        if not manifest.is_file():
            raise ValueError('A scoped melee bake needs the existing complete source manifest')
        previous = json.loads(manifest.read_text()).get('weapons', {})
        for name in names - selected:
            row = previous.get(name)
            if (not isinstance(row, dict) or row.get('armor_mask_exact') is not True or
                    row.get('hands', {}).get('procedural_fallback') is not False or
                    len(row.get('files', [])) != 4 or len(row.get('frames_used', [])) != 4 or
                    set(row.get('source_armor_masks_sha256', {})) != set(row.get('files', []))):
                raise ValueError('Missing or invalid unchanged source melee entry: ' + name)
            if any(Path(file).name != file or not out_path('weapons/' + file).is_file() for file in row['files']):
                raise ValueError('Missing unchanged source melee frame: ' + name)
            report[name] = row
    for asset, stem in WEAPONS:
        if only and asset not in only:
            continue
        with Timer('melee ' + asset):
            report[asset] = bake_weapon(asset, stem)
    out_path('weapons/melee.json').write_text(json.dumps(dict(
        note='4 frames per weapon sampled at %s of the fp melee clip; clip_ticks = source frame count at 30 Hz; '
             'ticks_per_frame = source frames between the sampled frames' % (PHASES,),
        weapons=report), indent=2) + '\n')
    for a, r in report.items():
        if selected and a not in selected:
            continue
        print('%s %s %s frames %s of %d, %d colours%s' % ('PASS' if r['colours'] <= 15 else 'FAIL', a, r['kind'], r['frames_used'], r['frame_count'], r['colours'], ' (team keys)' if r['team_keys'] else ''))
    return report


if __name__ == '__main__':
    main(sys.argv[1:] or None)
