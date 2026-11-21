"""Derive the Virtual Boy vehicle mechanics contract from selected source tags."""

import json
import math
from pathlib import Path
import sys


def _record(cache, path, tuning, halo, raw):
    vehicle = cache.tag("vehi", path)
    reader = tuning.Reader(cache)
    address = vehicle.address
    kind = "Vehicle"
    model = reader.dep(address, kind, "model")
    collision = reader.dep(address, kind, "collision model")
    physics = reader.dep(address, kind, "physics")
    if model is None or collision is None:
        raise ValueError(f"Missing model or collision tag for {path}")

    nodes = cache.model_nodes(model)
    world = halo.hierarchy(nodes, [(node["rotation"], node["translation"], 1.0) for node in nodes])
    markers = []
    for marker in cache.markers(model):
        index = marker["node"]
        position = marker["translation"]
        if 0 <= index < len(world):
            position = halo.transform_point(world[index], position)
        markers.append(dict(name=marker["name"], model_space=[round(value, 5) for value in position]))

    seat_type = raw.field(cache, kind, "seats").struct
    seats = []
    for row in reader.block(address, kind, "seats", seat_type, 16):
        fields = cache.fields(seat_type)
        yaw_rate = reader.flt(row, seat_type, "yaw rate")
        # Preserve the source-specific mixed units the existing runtime uses.
        yaw_deg = math.degrees(yaw_rate) if abs(yaw_rate) < 50 else yaw_rate
        seats.append(dict(marker=cache.string(row + fields["marker name"]),
                          camera_marker=cache.string(row + fields["camera marker name"]),
                          yaw_rate_deg_s=round(yaw_deg, 3),
                          yaw_max_deg=tuning.deg(reader.flt(row, seat_type, "yaw maximum")),
                          pitch_range_deg=[tuning.deg(value) for value in
                                           reader.val(row, seat_type, "pitch range", "<2f")]))

    weapon_type = raw.field(cache, kind, "weapons").struct
    weapons = []
    for row in reader.block(address, kind, "weapons", weapon_type, 8):
        weapon = cache.dependency(row, "weap")
        if weapon is not None:
            triggers = reader.block(weapon.address, "Weapon", "triggers", "WeaponTrigger", 4)
            magazines = reader.block(weapon.address, "Weapon", "magazines", "WeaponMagazine", 4)
            weapons.append(dict(tag=weapon.name,
                                triggers=[tuning.trigger(reader, trigger, index)
                                          for index, trigger in enumerate(triggers)],
                                magazines=[tuning.magazine(reader, magazine) for magazine in magazines]))

    physics_values = None
    if physics is not None:
        fields = ("air friction", "ground friction", "ground depth")
        physics_values = {field.replace(" ", "_"): reader.flt(physics.address, "Physics", field) for field in fields}
        mass_type = raw.field(cache, "Physics", "mass points").struct
        physics_values["mass_points"] = [
            dict(name=cache.string(row), position=[round(value, 5) for value in
                 reader.val(row, mass_type, "position", "<3f")])
            for row in reader.block(physics.address, "Physics", "mass points", mass_type, 64)]
    movement = ("maximum forward speed", "maximum reverse speed", "speed acceleration", "speed deceleration",
                "turn rate", "fixed gun pitch")
    return dict(tag=path, cache=cache.name, object=dict(bounding_radius=reader.flt(address, kind, "bounding radius")),
                unit=dict(rider_damage_fraction=reader.flt(address, kind, "rider damage fraction"),
                          aiming_velocity_maximum_deg_s=tuning.deg(reader.flt(address, kind, "aiming velocity maximum"))),
                vehicle={field.replace(" ", "_"): reader.flt(address, kind, field) for field in movement},
                seats=seats, weapons=weapons,
                model_markers=markers, model_nodes=[dict(name=node["name"], parent=node["parent"],
                    translation=[round(value, 5) for value in node["translation"]]) for node in nodes],
                collision=dict(maximum_body_vitality=reader.flt(collision.address, "ModelCollisionGeometry",
                                                                "maximum body vitality")),
                physics=physics_values)


def bake(workspace, output):
    """Read canonical source vehicles via the staged GBA tag and tuning tools."""
    sys.path[:0] = [str(workspace / "tools"), str(workspace / "tools/bake")]
    import bake_tuning
    import halo
    import source_vehicle_metadata

    specs = source_vehicle_metadata.SPECS
    caches = {name: halo.Cache(name) for name in sorted({name for name, _ in specs.values()})}
    vehicles = {key: _record(caches[name], path, bake_tuning, halo, source_vehicle_metadata)
                for key, (name, path) in specs.items()}
    result = dict(schema="halo-vb-source-vehicle-mechanics-v1", tick_hz=30, vehicles=vehicles)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Derived source mechanics for {len(vehicles)} vehicle variants", flush=True)


if __name__ == "__main__":
    bake(Path(sys.argv[1]), Path(sys.argv[2]))
