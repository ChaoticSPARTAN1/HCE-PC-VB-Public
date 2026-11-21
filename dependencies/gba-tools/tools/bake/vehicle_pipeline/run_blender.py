"""Headless vehicle stages; never connects to or edits an open Blender session."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
args=sys.argv[sys.argv.index('--')+1:]
phase,key,*tiers=args
if phase=='tiers':
    import vehremesh
    vehremesh.run(key,tiers or ['high','medium'])
elif phase=='sprites':
    import sprites_bpy
    sprites_bpy.render(key)
elif phase=='tyres':
    import tyre_sprites_bpy
    tyre_sprites_bpy.render(key)
elif phase=='details':
    import detail_bpy
    detail_bpy.render(key)
elif phase=='near-extensions':
    import near_extension
    near_extension.render(key)
else:raise ValueError('Unknown vehicle stage: '+phase)
