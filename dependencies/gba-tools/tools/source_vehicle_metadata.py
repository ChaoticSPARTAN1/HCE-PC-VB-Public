"""Extract the vehicle metadata contract directly from read-only owned tags.

This inexpensive step is independent of Blender/model work. It can repair a
metadata-only interrupted installation without invalidating completed meshes.
"""
import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/bake'))
import halo
import sources

SPECS = {
    'warthog': ('bloodgulch', r'vehicles\warthog\warthog'),
    'warthog_mp': ('deathisland', r'vehicles\warthog\mp_warthog'),
    'rwarthog': ('deathisland', r'vehicles\rwarthog\rwarthog'),
    'ghost': ('bloodgulch', r'vehicles\ghost\ghost_mp'),
    'ghost_pc': ('deathisland', r'vehicles\ghost\ghost_mp'),
    'scorpion': ('bloodgulch', r'vehicles\scorpion\scorpion_mp'),
    'banshee': ('deathisland', r'vehicles\banshee\banshee_mp'),
    'turret': ('deathisland', r'vehicles\c gun turret\c gun turret_mp'),
}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def field(c, kind, name):
    return next(value for _, value in c.defs.fields(kind) if value.name == name)


def native_fields(c, address, kind):
    """Native tag scalar/vector values; no rounded legacy dump is consulted."""
    out = {}
    scalar = {'int8': 'b', 'uint8': 'B', 'int16': 'h', 'uint16': 'H',
              'Index': 'h', 'int32': 'i', 'uint32': 'I'}
    floating = {'float', 'Angle', 'Fraction', 'Point2D', 'Point3D', 'Vector2D',
                'Vector3D', 'Euler2D', 'Euler3D', 'ColorRGB', 'ColorARGB',
                'Quaternion', 'Plane2D', 'Plane3D', 'Matrix'}
    for offset, f in c.defs.fields(kind):
        if not f.name or f.kind == 'pad':
            continue
        key = f.name.replace(' ', '_')
        if f.kind == 'TagDependency':
            tag = c.dependency(address + offset)
            out[key] = tag.name if tag else None
        elif f.type == 'TagString':
            out[key] = c.string(address + offset)
        elif f.type in floating or f.type in scalar or f.type in c.defs.enums or f.type in c.defs.bitfields:
            if f.type in floating:
                fmt = 'f' * (f.size * f.count // 4)
            elif f.type in scalar:
                fmt = scalar[f.type] * f.count
            elif f.type in c.defs.enums:
                fmt = 'h' * f.count
            else:
                fmt = {1: 'B', 2: 'H', 4: 'I'}[f.size] * f.count
            values = struct.unpack('<' + fmt, c.read(address + offset, struct.calcsize('<' + fmt)))
            if any(isinstance(v, float) and not math.isfinite(v) for v in values):
                raise ValueError('Non-finite source field: ' + kind + '.' + f.name)
            out[key] = values[0] if len(values) == 1 else list(values)
    return out


def extract_vehicle(c, key, path):
    vehicle = c.tag('vehi', path)
    vf = c.fields('Vehicle')
    model = c.dependency(vehicle.address + vf['model'], 'mode')
    collision = c.dependency(vehicle.address + vf['collision model'], 'coll')
    if model is None or collision is None:
        raise ValueError('Missing source vehicle model/collision: ' + key)
    nodes = c.model_nodes(model)
    names = [node['name'] for node in nodes]
    cf = c.fields('ModelCollisionGeometry')
    nk = field(c, 'ModelCollisionGeometry', 'nodes').struct
    nf = c.fields(nk)
    collision_names = [c.string(at + nf['name']) for at in c.block(collision.address + cf['nodes'], nk, 256)]
    sk = field(c, 'ModelCollisionGeometry', 'pathfinding spheres').struct
    sf = c.fields(sk)
    spheres = []
    for at in c.block(collision.address + cf['pathfinding spheres'], sk, 256):
        node = struct.unpack('<h', c.read(at + sf['node'], 2))[0]
        if node >= 0:
            if node >= len(collision_names) or collision_names[node] not in names:
                raise ValueError('Collision bone is absent from source model: ' + key)
            node = names.index(collision_names[node])
        center = list(struct.unpack('<3f', c.read(at + sf['center'], 12)))
        radius = struct.unpack('<f', c.read(at + sf['radius'], 4))[0]
        spheres.append(dict(node=node, center=center, radius=radius))
    wk = field(c, 'Vehicle', 'weapons').struct
    weapons = []
    for at in c.block(vehicle.address + vf['weapons'], wk, 16):
        refs = [(offset, f) for offset, f in c.defs.fields(wk) if f.kind == 'TagDependency']
        if len(refs) != 1:
            raise ValueError('Unsupported source vehicle weapon reference layout')
        weapon = c.dependency(at + refs[0][0], 'weap')
        if weapon:
            weapons.append(dict(tag=weapon.name, source_group='weap'))
    physics = c.dependency(vehicle.address + vf['physics'], 'phys')
    return dict(tag=path, cache=c.name + '.map', cache_path=str(c.path),
                vehicle=native_fields(c, vehicle.address, 'Vehicle'),
                weapons=weapons, model_nodes=nodes,
                collision=dict(tag=collision.name, pathfinding_spheres=spheres),
                physics=dict(tag=physics.name, fields=native_fields(c, physics.address, 'Physics')) if physics else None)


def validate_metadata(data):
    if not isinstance(data, dict) or not isinstance(data.get('vehicles'), dict):
        raise ValueError('Vehicle metadata has no canonical vehicle records; regenerate source metadata before model baking')
    vehicles = data['vehicles']
    for key in SPECS:
        if key not in vehicles:
            raise ValueError('Vehicle metadata missing canonical record: ' + key)
        row = vehicles[key]
        radius = row.get('vehicle', {}).get('ai_destination_radius')
        if not isinstance(radius, (float, int)) or not math.isfinite(radius) or radius < 0:
            raise ValueError('Vehicle metadata missing source AI destination radius: ' + key)
        weapons = row.get('weapons')
        if not isinstance(weapons, list) or not weapons or any(not w.get('tag') for w in weapons):
            raise ValueError('Vehicle metadata missing source weapon references: ' + key)
        nodes = row.get('model_nodes')
        spheres = row.get('collision', {}).get('pathfinding_spheres')
        if not nodes or not spheres:
            raise ValueError('Vehicle metadata missing source collision/model nodes: ' + key)
        for index, node in enumerate(nodes):
            translation, parent = node.get('translation'), node.get('parent')
            if (not isinstance(translation, (list, tuple)) or len(translation) != 3 or
                    any(not isinstance(v, (float, int)) or not math.isfinite(v) for v in translation) or
                    not isinstance(parent, int) or not -1 <= parent < len(nodes)):
                raise ValueError('Invalid source vehicle model node: ' + key)
            seen, current = set(), index
            while current >= 0:
                if current in seen:
                    raise ValueError('Cyclic source vehicle model nodes: ' + key)
                seen.add(current)
                current = nodes[current]['parent']
        for sphere in spheres:
            center, r, node = sphere.get('center'), sphere.get('radius'), sphere.get('node')
            if (not isinstance(center, list) or len(center) != 3 or
                    any(not isinstance(v, (float, int)) or not math.isfinite(v) for v in center) or
                    not isinstance(r, (float, int)) or not math.isfinite(r) or r <= 0 or
                    not isinstance(node, int) or not -1 <= node < len(nodes)):
                raise ValueError('Invalid source collision sphere: ' + key)
    return data


def extract_metadata():
    caches = {name: halo.Cache(name) for name in sorted({v[0] for v in SPECS.values()})}
    before = {str(c.path): digest(c.path) for c in caches.values()}
    vehicles = {key: extract_vehicle(caches[name], key, path) for key, (name, path) in SPECS.items()}
    if before != {str(c.path): digest(c.path) for c in caches.values()}:
        raise ValueError('Owned vehicle source caches changed during extraction')
    return validate_metadata(dict(schema='hce-gba-vehicle-metadata-v3', tick_hz=30,
        units='Native tag values: radians for angles; vehicle speeds and accelerations are per 30 Hz source tick. Model coordinates are x forward, y left, z up.',
        canonical={key: dict(cache=name, tag=path) for key, (name, path) in SPECS.items()},
        source_caches=before, vehicles=vehicles))


def write_metadata(folder):
    data = extract_metadata()
    folder = Path(folder).resolve()
    if not sources.is_output_path(folder):
        raise ValueError('Vehicle metadata output must remain in ignored project output folders')
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'vehicles.json'
    temporary = folder / 'vehicles.metadata.tmp'
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(target)
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path, default=sources.OUT / 'vehicles')
    ap.add_argument('--check-only', action='store_true', help='Read and validate source tags without writing output')
    ap.add_argument('--validate', type=Path, help='Validate existing metadata without extracting or writing')
    args = ap.parse_args(argv)
    data = validate_metadata(json.loads(args.validate.read_text())) if args.validate else extract_metadata() if args.check_only else write_metadata(args.out)
    print(json.dumps(dict(ok=True,vehicles=list(data['vehicles']),source_caches=data.get('source_caches',{}),written=not(args.validate or args.check_only)),indent=2))


if __name__ == '__main__':
    main()
