"""Packed, version-preserving Blender checkpoints inside this recipe's work area."""
import hashlib,json,re,time
from pathlib import Path
from pipeline_config import WORK

def new_path(folder,stem):
    folder=Path(folder).resolve();folder.relative_to(WORK.resolve())
    stem=re.sub(r'[^A-Za-z0-9_.-]+','_',stem).strip('_')
    if not stem:raise ValueError('Empty scene checkpoint name')
    folder.mkdir(parents=True,exist_ok=True);base=folder/(stem+'_002.blend')
    if not base.exists():return base
    stamp=time.time_ns()
    for index in range(1000):
        candidate=folder/('%s_%d_%d_002.blend'%(stem,stamp,index))
        if not candidate.exists():return candidate
    raise ValueError('Unable to choose an unused scene checkpoint filename')

def save(folder,stem,copy=False):
    import bpy
    path=new_path(folder,stem)
    for material in bpy.data.materials:
        if material.use_nodes:
            for node in material.node_tree.nodes:
                if node.type=='TEX_IMAGE' and node.image and (not node.image.packed_file or node.image.is_dirty):
                    node.image.pack()  # Includes generated atlas pages, not just FILE images.
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(path),relative_remap=False,compress=True,copy=copy)
    packed=[dict(name=image.name,bytes=image.packed_file.size) for image in bpy.data.images if image.packed_file]
    for material in bpy.data.materials:
        if material.use_nodes:
            for node in material.node_tree.nodes:
                if node.type=='TEX_IMAGE' and node.image and not node.image.packed_file:
                    raise ValueError('Checkpoint has an external texture: '+node.image.name)
    result=dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),packed_images=packed,
                objects=[object.name for object in bpy.data.objects],version_preserved=True)
    path.with_suffix('.json').write_text(json.dumps(result,indent=2)+'\n')
    return path
