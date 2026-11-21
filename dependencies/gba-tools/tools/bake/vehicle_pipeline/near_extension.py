"""Extra highest-source near views; no remeshing or open Blender session."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import sprites_bpy

def render(key):
    sprites_bpy.render(key,detail=True,detail_pitches=(30,45),detail_extension=True)

if __name__=='__main__':
    arguments=sys.argv[sys.argv.index('--')+1:]
    if len(arguments)!=1:raise ValueError('Expected one vehicle key')
    render(arguments[0])
