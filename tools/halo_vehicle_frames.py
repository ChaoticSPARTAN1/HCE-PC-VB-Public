"""Render an owned vehicle with the Virtual Boy far-sprite camera framing."""

from pathlib import Path
import sys


def main():
    workspace, key = sys.argv[sys.argv.index("--") + 1:]
    sys.path.insert(0, str(Path(workspace) / "tools/bake/vehicle_pipeline"))
    import sprites_bpy

    if key in ("warthog", "rwarthog"):
        # The VB shows the complete Warthog in one silhouette. Preserve its
        # centre and scale from the complete unrotated model's bounds.
        build = sprites_bpy.build

        def complete_hull(name):
            model, hull, gun = build(name)
            if gun is not None:
                gun.hide_render = False
            return model, hull, None

        sprites_bpy.build = complete_hull
    sprites_bpy.render(key)


if __name__ == "__main__":
    main()
