"""Owned multiplayer character, with shader-derived armor color keys.

The source model, textures, animations and all rendered output remain local.
Authored code contains no substitute armor geometry or painted color mask.
"""
import struct

import halo
import materials


class Body:
    def __init__(self, cache):
        self.cache = cache
        unit = cache.tag('bipd', r'characters\cyborg_mp\cyborg_mp')
        fields = cache.fields('Object')
        self.model = cache.dependency(unit.address + fields['model'])
        self.graph = cache.dependency(unit.address + fields['animation graph'])
        if self.model is None or self.graph is None:
            raise ValueError('Multiplayer character model/animation dependency missing')
        self.nodes = cache.model_nodes(self.model)
        self.markers = {m['name']: m for m in cache.markers(self.model)}
        self.parts = cache.model(self.model.name, material_reader=self.material)
        # Shield layers belong to the transient hit effect, never the base body.
        self.parts = [p for p in self.parts if p['shader'].group_name == 'soso']
        if not self.parts:
            raise ValueError('No opaque multiplayer character parts')

    def material(self, cache, tag):
        m = materials.read_material(cache, tag, target=512)
        if tag.group_name == 'soso':
            f = cache.fields('ShaderModel')
            color_source = struct.unpack('<H', cache.read(tag.address + f['change color source'], 2))[0]
            if color_source and m.get('multi'):
                # These are Xbox v5 caches, including installer-normalized PC
                # caches. Their classic multipurpose blue channel is color change.
                m['team_mask'] = m['multi']
                m['team_channel'] = 2
        return m

    def posed(self, world):
        matrices = []
        for node in self.nodes:
            if node['name'] not in world:
                raise ValueError('Animation lacks model node ' + node['name'])
            matrices.append(halo.multiply(world[node['name']], halo.inverse_bind(node['inverse'])))
        return halo.skin_parts(self.parts, matrices)

    def hand_matrix(self, world):
        marker = self.markers['right hand']
        node = self.nodes[marker['node']]['name']
        return halo.multiply(world[node], halo.orientation(marker['rotation'], marker['translation']))

    def grounded(self, world):
        parts = self.posed(world)
        floor = min(v[2] for p in parts for v in p['vertices'])
        return {name: tuple(tuple(row[j] - (floor if i == 2 and j == 3 else 0)
                                 for j in range(4)) for i, row in enumerate(matrix))
                for name, matrix in world.items()}

    def receipt(self):
        return dict(cache=self.cache.name, model=self.model.name, graph=self.graph.name,
                    color_mask='Xbox multipurpose blue; shader change color source',
                    shield_in_base=False)
