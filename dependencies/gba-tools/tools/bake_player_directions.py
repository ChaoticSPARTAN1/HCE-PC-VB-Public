"""Bake source backward/strafe and crouch-walk cycles without replacing base rows."""
import hashlib,json,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools/bake'))
import bake_soldier_weapons as body
import sources
BaseRows=body.Rows
STATES=('back','left','right','crouch_front','crouch_back','crouch_left','crouch_right')
KEYS={(255,0,255),(192,0,192),(128,0,128)}

class DirectionRows(BaseRows):
    def poses(self):
        out=[];stand=self.move.removesuffix('move-front');crouch=self.crouch.removesuffix('idle')
        names=[stand+'move-'+direction for direction in ('back','left','right')]+[crouch+'move-'+direction for direction in ('front','back','left','right')]
        for state,name in zip(STATES,names):
            if not self.d.has_clip_any(name):raise ValueError('Missing source movement clip: '+name)
            clip=self.d.clip(name);samples=[i*clip.count//4 for i in range(4)]
            self.meta.append(dict(state=state,first=len(out),count=4,clip=name,duration=clip.count,frames=samples))
            for frame in samples:out.append((state,self.d.pose(name,frame,ground=False)))
        return out

def main(argv):
    only=set(argv);drivers={};palette=json.loads((sources.OUT/'sprites/player_palette.json').read_text())
    colors=[tuple(c) for c in palette['colors'] if tuple(c) not in KEYS]
    carrier=Image.new('P',(1,1));carrier.putpalette([v for rgb in colors+[colors[-1]]*(256-len(colors)) for v in rgb])
    target=sources.OUT/'players';target.mkdir(exist_ok=True)
    original=(body.Rows,body.ROWS,body.out_path)
    try:
        body.Rows=DirectionRows;body.ROWS=28
        for asset,stem in body.WEAPONS:
            if only and asset not in only:continue
            def redirect(relative,asset=asset):
                p=Path(relative)
                return target/(('source_' if p.parent.name=='preview' else '')+'directional_'+asset+p.suffix)
            body.out_path=redirect
            cache=body.weapon_cache(stem)
            if cache.name not in drivers:drivers[cache.name]=body.soldier.Driver(cache)
            body.bake_sheet(cache,drivers[cache.name],asset,stem)
            raw_path=target/('source_directional_'+asset+'.png');dest=target/('directional_'+asset+'.png')
            raw=Image.open(raw_path).convert('RGBA');quant=raw.convert('RGB').quantize(palette=carrier,dither=Image.Dither.NONE).convert('RGB')
            pixels=[p if not p[3] or p[:3] in KEYS else q+(p[3],) for p,q in zip(raw.getdata(),quant.getdata())]
            if any(bool(a[3] and a[:3] in KEYS)!=bool(b[3] and b[:3] in KEYS) for a,b in zip(raw.getdata(),pixels)):
                raise ValueError('Directional armor mask changed: '+asset)
            im=Image.new('RGBA',raw.size);im.putdata(pixels);im.save(dest)
            path=dest.with_suffix('.json');meta=json.loads(path.read_text());meta.update(file=str(dest.relative_to(sources.OUT)),
                armor_keys_exact=True,source_sha256=hashlib.sha256(raw_path.read_bytes()).hexdigest(),output_sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),
                palette_colors_sha256=hashlib.sha256(json.dumps(palette['colors']).encode()).hexdigest())
            path.write_text(json.dumps(meta,indent=2)+'\n')
            print(asset,raw.size,'seven source movement cycles; exact armor mask',flush=True)
    finally:body.Rows,body.ROWS,body.out_path=original

if __name__=='__main__':main(sys.argv[1:])
