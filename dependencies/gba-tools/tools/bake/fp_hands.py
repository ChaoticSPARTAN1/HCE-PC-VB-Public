"""Owned first-person hand geometry, textures and skin weights from globals.

The weapon animation graph drives the shared source hand skeleton. There is no
procedural mesh or missing-bone fallback: incomplete inputs fail the bake.
"""
import hashlib
import json
import struct

import halo
import materials

_BODIES = {}


class Hands:
    def __init__(self, cache):
        self.cache = cache
        globals_tag = cache.tag('matg', r'globals\globals')
        interfaces = cache.block(globals_tag.address + cache.fields('Globals')['first person interface'],
                                 'GlobalsFirstPersonInterface', 8)
        if not interfaces:
            raise ValueError('Source globals has no first-person interface')
        self.model = cache.dependency(interfaces[0] + cache.fields('GlobalsFirstPersonInterface')['first person hands'], 'mode')
        if self.model is None:
            raise ValueError('Source globals has no first-person hands model')
        self.nodes = cache.model_nodes(self.model)
        self.parts = cache.model(self.model.name, lod='super high', material_reader=self.material)
        if not self.parts or not all(p['shader'].group_name == 'soso' for p in self.parts):
            raise ValueError('Missing or unsupported first-person hand geometry')
        geometry = [{'vertices': p['vertices'], 'triangles': p['triangles'], 'shader': p['shader'].name} for p in self.parts]
        self.geometry_sha256 = hashlib.sha256(json.dumps(geometry, separators=(',', ':')).encode()).hexdigest()

    def material(self, cache, tag):
        material = materials.read_material(cache, tag, target=512)
        if tag.group_name == 'soso':
            field = cache.fields('ShaderModel')['change color source']
            if struct.unpack('<H', cache.read(tag.address + field, 2))[0] and material.get('multi'):
                material['team_mask'] = material['multi']
                material['team_channel'] = 2  # Xbox multipurpose blue = change color
        return material

    def posed(self, graph, clip, index, overlays=()):
        nodes = self.cache.graph_nodes(graph)
        names = [n['name'] for n in nodes]
        missing = [n['name'] for n in self.nodes if n['name'] not in names]
        if missing:
            raise ValueError('First-person animation lacks hand bones: ' + ', '.join(missing))
        channels = clip.frame(index)
        for overlay, frame in overlays:
            channels = halo.apply_overlay(channels, overlay.frame(frame))
        world = halo.hierarchy(nodes, channels)
        matrices = [halo.multiply(world[names.index(node['name'])], halo.inverse_bind(node['inverse'])) for node in self.nodes]
        return halo.skin_parts(self.parts, matrices)

    def receipt(self):
        return dict(geometry='owned first-person hands, full source geometry', cache=self.cache.name,
                    model=self.model.name, geometry_sha256=self.geometry_sha256,
                    triangles=sum(len(p['triangles']) for p in self.parts),
                    vertices=sum(len(p['vertices']) for p in self.parts), nodes=len(self.nodes),
                    shaders=[p['shader'].name for p in self.parts],
                    armor_mask='shader change-color source; Xbox multipurpose blue',
                    skinning='source vertex weights, inverse bind and weapon animation bone names',
                    procedural_fallback=False)


def body(cache):
    key = id(cache)
    if key not in _BODIES:
        _BODIES[key] = Hands(cache)
    return _BODIES[key]


def build_hands(cache, graph, clip, index, overlays=()):
    return body(cache).posed(graph, clip, index, overlays)


def receipt(cache):
    return body(cache).receipt()
