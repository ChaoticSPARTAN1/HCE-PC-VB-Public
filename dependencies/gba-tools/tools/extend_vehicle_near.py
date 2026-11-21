"""Append authenticated 30/45 degree highest-source captures to near sprites.

The base cells and PNG bytes are retained. This stage only assembles already
rendered frames; it never remeshes a vehicle or starts Blender.
"""
import argparse,hashlib,json,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/bake/vehicle_pipeline'))
import detail_sheet
import sprite_sheet
from pipeline_config import WORK


def main(key):
    folder=WORK/'sprites';base_path=folder/(key+'_near.json')
    base=json.loads(base_path.read_text())
    if base.get('near_pitch_max')==45:
        # Repeating an invalidated assembly stage must not require rerendering
        # or a manual deletion. Restore only the unchanged original bank.
        base['cells']=[cell for cell in base['cells'] if cell.get('set')!='original-highest-near-extension']
        base['sheets']={name:receipt for name,receipt in base['sheets'].items() if name in base['base_sheet_sha256']}
        base['fidelity']['checked']=len(base['cells'])
        base['fidelity']['min']=min(cell['iou'] for cell in base['cells'])
        if base.get('turret_lookup',{}).get('96'):
            base['turret_lookup']['96']={pose:code for pose,code in base['turret_lookup']['96'].items() if float(pose.split('/')[1]) in (-12,0,12)}
    original_hashes={name:hashlib.sha256((folder/name).read_bytes()).hexdigest() for name in base['sheets']}
    original_cells=json.loads(json.dumps(base['cells']))
    detail_sheet.main(key,extension=True)
    extra=json.loads((folder/(key+'_near_extension.json')).read_text())
    if extra['source_geometry_sha256']!=base['source_geometry_sha256']:
        raise ValueError('Near extension geometry differs from the base: '+key)
    for field in ('radius','centre','pivot'):
        if extra[field]!=base[field]:raise ValueError('Near extension registration differs: '+key+' '+field)
    offset=max(cell['index'] for cell in base['cells'])+1
    relocate=lambda code:((code>>1)+offset)*2+(code&1)
    base['cells'] += [dict(cell,index=cell['index']+offset) for cell in extra['cells']]
    base['sheets'].update(extra['sheets'])
    base['lookup']['96']=sprite_sheet.lookup([(c['index'],0,c['yaw'],c['pitch'],c['roll']) for c in base['cells'] if c['part']!='turret'])
    if extra.get('turret_lookup',{}).get('96'):
        base.setdefault('turret_lookup',{}).setdefault('96',{}).update({pose:relocate(code) for pose,code in extra['turret_lookup']['96'].items()})
    base['near_pitch_max']=45
    base['extension_checkpoint']=extra['checkpoint']
    base['extension_checkpoint_sha256']=extra['checkpoint_sha256']
    base['base_sheet_sha256']=original_hashes
    base['extension_fidelity']=extra['fidelity']
    base['fidelity']['min']=min(base['fidelity']['min'],extra['fidelity']['min'])
    base['fidelity']['checked']+=extra['fidelity']['checked']
    if base['cells'][:len(original_cells)]!=original_cells:raise ValueError('Base near cell metadata changed')
    for name,expected in original_hashes.items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=expected:raise ValueError('Base near pixels changed')
    base_path.write_text(json.dumps(base,indent=1)+'\n')
    print(key,'near extension appended',len(extra['cells']),'cells; source96 pitch coverage45; base unchanged',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('keys',nargs='+')
    for key in parser.parse_args().keys:main(key)
