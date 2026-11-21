"""Pack the open headless vehicle review into a separate portable _002 file."""
import json,sys
from pathlib import Path
import bpy

destination=Path(sys.argv[sys.argv.index('--')+1]).resolve()
if not destination.name.endswith('_002.blend'):raise ValueError('Expected an _002 Blender filename')
if destination.exists():raise ValueError('Preserve existing Blender checkpoints; choose a new versioned output filename')
packed=[]
for image in bpy.data.images:
    if image.type in ('RENDER_RESULT','COMPOSITING'):continue
    if not image.packed_file:
        if image.source=='FILE':
            path=Path(bpy.path.abspath(image.filepath))
            if not path.is_file():
                if image.users:raise ValueError('Referenced texture is missing: '+str(path))
                continue
        elif not image.has_data:
            if image.users:raise ValueError('Referenced generated texture has no pixels: '+image.name)
            continue
        image.pack()  # FILE images may be lazily loaded; has_data alone is insufficient
    if not image.packed_file:raise ValueError('Texture did not pack: '+image.name)
    packed.append(dict(name=image.name,bytes=image.packed_file.size))
if not packed:raise ValueError('Vehicle library has no packed textures')
destination.parent.mkdir(parents=True,exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(destination),relative_remap=False,compress=True)
receipt=dict(file=destination.name,packed_images=packed,objects=[o.name for o in bpy.data.objects],
             blender=bpy.app.version_string,source_assets='owned-source vehicle preparation; review objects keep their layout offsets')
destination.with_suffix('.json').write_text(json.dumps(receipt,indent=2)+'\n')
print('Portable vehicle library:',destination,flush=True)
