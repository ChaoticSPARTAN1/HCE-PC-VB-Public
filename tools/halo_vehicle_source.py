"""Derive the Virtual Boy vehicle mechanics contract from selected source tags."""

import json
import math
from pathlib import Path
import sys


def driver_camera(source, vehicle_path):
    """Read the primary third-person camera track from the controlling seat."""
    vehicle = source.tag("vehi", vehicle_path)
    vehicle_fields = source.fields("Vehicle")
    seat_fields = source.fields("UnitSeat")
    seats = source.block(vehicle.address + vehicle_fields["seats"], "UnitSeat", 16)
    seat = next(row for row in seats if source.value(row, "UnitSeat", "flags", "<I")[0] & (1 << 4))
    track_row = source.block(seat + seat_fields["camera tracks"], "UnitCameraTrack", 2)[0]
    track = source.dependency(track_row, "trak")
    rows = source.block(track.address + source.fields("CameraTrack")["control points"],
                        "CameraTrackControlPoint", 16)
    points = []
    for index, row in enumerate(rows):
        xyz = source.value(row, "CameraTrackControlPoint", "position", "<3f")
        q = source.value(row, "CameraTrackControlPoint", "orientation", "<4f")
        pitch = round(math.atan2(q[1], q[3]) * 1024 / math.pi)
        if abs(q[0]) > .001 or abs(q[2]) > .001 or pitch != index * 64 - 256:
            raise ValueError(f"Unsupported authored chase camera orientation: {track.name}")
        points.append(dict(position=xyz, orientation=q, view_pitch=pitch))
    if len(points) != 9:
        raise ValueError(f"Expected nine authored positions in {track.name}")
    field_of_view, = source.value(vehicle.address, "Vehicle", "camera field of view", "<f")
    stiffness, = source.value(vehicle.address, "Vehicle", "camera stiffness", "<f")
    weapon_row = source.block(vehicle.address + vehicle_fields["weapons"], "UnitWeapon", 16)[0]
    weapon = source.dependency(weapon_row, "weap")
    aim_range, = source.value(weapon.address, "Weapon", "autoaim range", "<f")
    if not aim_range > 0:
        raise ValueError(f"Missing source mounted sight range: {weapon.name}")
    return dict(cache=source.name, vehicle=vehicle_path, track=track.name, points=points,
                source_fov_degrees=math.degrees(field_of_view), source_stiffness=stiffness,
                seat=source.string(seat + seat_fields["marker name"]), weapon=weapon.name,
                sight_range=aim_range)


def mounted_sources(xbox, pc):
    return (
        (pc, r"vehicles\rwarthog\rwarthog"),
        (pc, r"vehicles\c gun turret\c gun turret_mp"),
        (xbox, r"vehicles\warthog\warthog"),
        (xbox, r"vehicles\ghost\ghost_mp"),
        (pc, r"vehicles\banshee\banshee_mp"),
        (xbox, r"vehicles\scorpion\scorpion_mp"),
    )


def mounted_cameras(xbox, pc):
    return [driver_camera(source, path) for source, path in mounted_sources(xbox, pc)]


def vehicle_contact_damage(xbox, pc):
    """Resolve the source globals vehicle collision damage and vehicle flags."""
    details = []
    for source in (xbox, pc):
        globals_tag = source.tag("matg", r"globals\globals")
        falling, = source.block(globals_tag.address + source.fields("Globals")["falling damage"],
                                "GlobalsFallingDamage", 1)
        effect = source.dependency(falling + source.fields("GlobalsFallingDamage")["vehicle collision damage"],
                                   "jpt!")
        kind = "DamageEffect"
        lower, = source.value(effect.address, kind, "damage lower bound", "<f")
        upper = source.value(effect.address, kind, "damage upper bound", "<2f")
        armor, = source.value(effect.address, kind, "cyborg armor", "<f")
        shield, = source.value(effect.address, kind, "cyborg energy shield", "<f")
        flags, = source.value(effect.address, kind, "damage flags", "<I")
        if lower != upper[0] or lower != upper[1] or lower <= 0 or armor <= 0 or shield <= 0 or flags:
            raise ValueError(f"Unsupported source vehicle contact damage: {effect.name}")
        sound = source.dependency(effect.address + source.fields(kind)["sound"], "snd!")
        if sound:
            raise ValueError(f"Unexpected dedicated vehicle contact sound: {effect.name}")
        details.append(dict(cache=source.name, tag=effect.name, damage=lower,
                            shield_multiplier=shield, armor_multiplier=armor, flags=flags))
    if {k: v for k, v in details[0].items() if k != "cache"} != {
            k: v for k, v in details[1].items() if k != "cache"}:
        raise ValueError("Xbox and PC vehicle contact damage must agree")

    roles = []
    for source, path in mounted_sources(xbox, pc):
        vehicle = source.tag("vehi", path)
        flags, = source.value(vehicle.address, "Vehicle", "vehicle flags", "<I")
        roles.append(dict(cache=source.name, vehicle=path, flags=flags, enabled=bool(flags & (1 << 7))))
    for role, path in ((2, r"vehicles\warthog\mp_warthog"), (3, r"vehicles\ghost\ghost_mp"),
                       (5, r"vehicles\scorpion\scorpion_mp")):
        vehicle = pc.tag("vehi", path)
        flags, = pc.value(vehicle.address, "Vehicle", "vehicle flags", "<I")
        if roles[role]["enabled"] != bool(flags & (1 << 7)):
            raise ValueError(f"Xbox and PC vehicle contact flags differ for {path}")

    return dict(damage_effects=details, roles=roles,
                source_body_speed_wu_per_second=2,
                source_relative_speed_wu_per_second=1,
                source_disembark_protection_seconds=3)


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
