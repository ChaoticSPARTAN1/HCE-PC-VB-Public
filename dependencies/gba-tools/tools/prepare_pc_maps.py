"""Derive private v5 converter caches from read-only retail PC v7 maps.

Requires external Invader command-line tools, its definitions, and FFmpeg.
Outputs are local converter inputs, not Xbox-playable or distributable maps.
Ogg framing: https://xiph.org/ogg/doc/framing.html
"""
import argparse,hashlib,json,os,re,shutil,struct,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools/extract'),str(ROOT/'tools/bake')]
import mapcache
from cc0.tagdefs import TagDefinitions
NAMES=[n for n,_,origin in mapcache.MULTIPLAYER if origin=='pc']
TOOLS=('extract','convert','refactor','bludgeon','edit','sound','build')

def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def output_root(path,source):
    path=Path(path).resolve();source=Path(source).resolve()
    try:relative=path.relative_to(ROOT/'assets-local')
    except ValueError:raise ValueError('PC converter outputs must remain under this project\'s assets-local folder')
    if not relative.parts or path==source or path in source.parents or source in path.parents:
        raise ValueError('PC converter source/output folders overlap')
    return path

def ogg_streams(data):
    """Extract complete, CRC-checked sequential logical streams from a HEK sound."""
    table=[]
    for i in range(256):
        value=i<<24
        for _ in range(8):value=((value<<1)^(0x04C11DB7 if value&0x80000000 else 0))&0xffffffff
        table.append(value)
    cursor=0;stream=bytearray();serial=None;sequence=None;out=[]
    while True:
        start=data.find(b'OggS',cursor)
        if start<0:break
        if start+27>len(data) or data[start+4]!=0 or data[start+5]&~7:
            raise ValueError('Malformed embedded Ogg header')
        flags=data[start+5];header_end=start+27+data[start+26]
        if header_end>len(data):raise ValueError('Truncated Ogg lacing table')
        end=header_end+sum(data[start+27:header_end])
        if end>len(data):raise ValueError('Truncated Ogg page')
        page=bytearray(data[start:end]);page_serial,page_sequence=struct.unpack_from('<II',page,14)
        if flags&2:
            if stream or page_sequence!=0:raise ValueError('Overlapping or incomplete Ogg streams')
            serial=page_serial;sequence=0
        if serial is None or page_serial!=serial or page_sequence!=sequence:
            raise ValueError('Embedded Ogg page sequence is not contiguous')
        stored=struct.unpack_from('<I',page,22)[0];page[22:26]=b'\0'*4;crc=0
        for byte in page:crc=((crc<<8)^table[((crc>>24)^byte)&255])&0xffffffff
        if crc!=stored:raise ValueError('Embedded Ogg CRC mismatch')
        stream.extend(data[start:end]);cursor=end;sequence+=1
        if flags&4:out.append(bytes(stream));stream.clear();serial=None
    if stream:raise ValueError('Embedded Ogg stream has no end page')
    return out

def component(name):
    if not name or name in ('.','..') or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or name[-1:] in ('.',' '):
        raise ValueError('Unsafe source sound permutation name: '+repr(name))
    return name

class Converter:
    def __init__(self,args):
        self.a=args;self.source=args.source.resolve();self.dest=output_root(args.out,self.source)
        paths=[self.source/(name+'.map') for name in args.maps]+[self.source/'bitmaps.map',self.source/'sounds.map']
        for name in args.maps:mapcache.validate(self.source/(name+'.map'),name,versions=(7,))
        paths += [args.tools/('invader-'+tool+'.exe') for tool in TOOLS]+[args.ffmpeg,Path(__file__)]
        paths += sorted(args.definitions.glob('*.json'))+[args.definitions.parents[3]/'include/invader/hek/fourcc.hpp']
        if not list(args.definitions.glob('*.json')):raise ValueError('Missing Invader definitions')
        self.inputs={str(path.resolve()):sha(path) for path in paths}
        self.identity=hashlib.sha256(json.dumps(dict(files=self.inputs,maps=args.maps),sort_keys=True).encode()).hexdigest()
        self.work=self.dest/'work'/self.identity[:16];self.tags=self.work/'tags';self.maps=self.work/'maps'
        self.log=self.work/'logs';self.done=self.work/'completed'
        for path in (self.tags,self.maps,self.log,self.done):path.mkdir(parents=True,exist_ok=True)
        (self.work/'inputs.json').write_text(json.dumps(dict(identity=self.identity,files=self.inputs),indent=2)+'\n')
        self.number=0

    def invoke(self,tool,*arguments):
        command=[str(self.a.tools/('invader-'+tool+'.exe')),*map(str,arguments)]
        result=subprocess.run(command,capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.number+=1
        (self.log/('%06d-%s.log'%(self.number,tool))).write_bytes(result.stdout+result.stderr)
        text=(result.stdout+result.stderr).decode('utf-8',errors='replace')
        if result.returncode:raise RuntimeError('Invader '+tool+' failed: '+text[-5000:])
        return result.stdout.decode('utf-8',errors='strict').strip()

    def stage(self,name,action):
        receipt=self.done/(name+'.json')
        if receipt.is_file():print('PC converter cache:',name,flush=True);return
        print('PC converter:',name,flush=True);details=action()
        receipt.write_text(json.dumps(dict(identity=self.identity,stage=name,details=details),indent=2)+'\n')

    def hud(self):
        definitions=TagDefinitions(self.a.definitions);memo={};changes=[]
        def has_flags(kind):
            if kind not in memo:
                memo[kind]=False
                memo[kind]=any(field.type=='HUDInterfaceScalingFlags' or
                    (field.kind in ('struct','TagReflexive') and has_flags(field.struct)) for _,field in definitions.fields(kind))
            return memo[kind]
        for suffix,kind in (('unit_hud_interface','UnitHUDInterface'),('weapon_hud_interface','WeaponHUDInterface'),('grenade_hud_interface','GrenadeHUDInterface')):
            for path in sorted(self.tags.rglob('*.'+suffix)):
                tag=str(path.relative_to(self.tags));edits=[]
                def walk(structure,prefix=''):
                    for _,field in definitions.fields(structure):
                        key=prefix+field.name.replace(' ','_')
                        if field.type=='HUDInterfaceScalingFlags':
                            flag=key+'.use_high_res_scale';value=self.invoke('edit','-t',self.tags,tag,'-G',flag)
                            if value not in ('0','1'):raise ValueError('Unexpected HUD flag value: '+value)
                            if value=='1':
                                edits.extend(('-S',flag,'0'));stem=key.removesuffix('scaling_flags')
                                for axis in ('width','height'):
                                    target=stem+axis+'_scale';scale=float(self.invoke('edit','-t',self.tags,tag,'-G',target))
                                    edits.extend(('-S',target,str((scale or 1)*.5)))
                                changes.append(dict(tag=tag,flag=flag,scale=.5))
                        elif field.kind in ('struct','TagReflexive') and has_flags(field.struct):
                            if field.kind=='struct':walk(field.struct,key+'.')
                            else:
                                count=int(self.invoke('edit','-t',self.tags,tag,'-C',key))
                                for index in range(count):walk(field.struct,key+'[%d].'%index)
                walk(kind)
                if edits:self.invoke('edit','-t',self.tags,tag,*edits)
        return changes

    def sounds(self):
        changes=[];data_root=self.work/'decoded-audio'
        for path in sorted(self.tags.rglob('*.sound')):
            data=path.read_bytes()
            if b'OggS' not in data:continue
            streams=ogg_streams(data);tag=str(path.relative_to(self.tags));permutations=[]
            for pitch_index in range(int(self.invoke('edit','-t',self.tags,tag,'-C','pitch_ranges'))):
                prefix='pitch_ranges[%d]'%pitch_index
                pitch=component(self.invoke('edit','-t',self.tags,tag,'-G',prefix+'.name'))
                for index in range(int(self.invoke('edit','-t',self.tags,tag,'-C',prefix+'.permutations'))):
                    name=component(self.invoke('edit','-t',self.tags,tag,'-G',prefix+'.permutations[%d].name'%index))
                    permutations.append((pitch,name))
            if len(streams)!=len(permutations) or len(set(permutations))!=len(permutations):
                raise ValueError('Mixed/split sound permutations require explicit support: '+tag)
            for encoded,(pitch,name) in zip(streams,permutations):
                dest=data_root/path.relative_to(self.tags).with_suffix('')/pitch/(name+'.wav');dest.parent.mkdir(parents=True,exist_ok=True)
                subprocess.run([str(self.a.ffmpeg),'-hide_banner','-loglevel','error','-y','-f','ogg','-i','pipe:0','-acodec','pcm_s16le',str(dest)],input=encoded,check=True,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.invoke('sound','-t',self.tags,'-d',data_root,'-F','xbox_adpcm','-j','2',tag.removesuffix('.sound'))
            changes.append(dict(tag=tag,permutations=len(streams)))
        return changes

    def run(self):
        for name in self.a.maps:
            self.stage('extract-'+name,lambda name=name:self.invoke('extract','-O','-m',self.source,'-t',self.tags,self.source/(name+'.map')))
        for original,target in (('gbxmodel','model'),('shader_transparent_chicago_extended','shader_transparent_chicago')):
            def convert(original=original,target=target):
                self.invoke('convert','-O','-t',self.tags,'-g',original,target,'-b','*.'+original)
                self.invoke('refactor','-t',self.tags,'-M','no-move','-g',original,target)
            self.stage('convert-'+original,convert)
        for repair in ('invalid-indices','invalid-enums'):
            self.stage(repair,lambda repair=repair:self.invoke('bludgeon','-t',self.tags,'-T',repair,'-b','*'))
        # Retail PC references bitmap 2 in this one-image source sheet.
        lens=r'vehicles\scorpion\headlights scorpion.lens_flare'
        if (self.tags/lens.replace('\\','/')).is_file():
            self.stage('headlight-index',lambda:self.invoke('edit','-t',self.tags,lens,'-S','reflections[0].bitmap_index','0'))
        self.stage('hud-scales',self.hud);self.stage('sound-codecs',self.sounds)
        for name in self.a.maps:
            def build(name=name):
                self.invoke('build','-g','xbox-ntsc','-E','-H','-t',self.tags,'-o',self.maps/(name+'.map'),chr(92).join(('levels','test',name,name)))
                return dict(map_sha256=sha(self.maps/(name+'.map')))
            self.stage('build-'+name,build)
            mapcache.validate(self.maps/(name+'.map'),name,versions=(5,))
            cached=json.loads((self.done/('build-'+name+'.json')).read_text())
            if cached['details']['map_sha256']!=sha(self.maps/(name+'.map')):
                raise ValueError('Cached PC converter output changed; use a clean output folder: '+name)
        if any(sha(path)!=digest for path,digest in self.inputs.items()):raise RuntimeError('PC converter inputs changed during conversion')
        ready=self.dest/'maps';ready.mkdir(exist_ok=True)
        for name in self.a.maps:
            source=self.maps/(name+'.map');temporary=tempfile.NamedTemporaryFile(prefix='.'+name+'-',suffix='.tmp',dir=ready,delete=False)
            tmp=Path(temporary.name)
            try:
                with temporary as stream,source.open('rb') as source_stream:
                    shutil.copyfileobj(source_stream,stream);stream.flush();os.fsync(stream.fileno())
                if sha(tmp)!=sha(source):raise RuntimeError('PC converter copy verification failed: '+name)
                tmp.replace(ready/(name+'.map'))
            finally:
                temporary.close();tmp.unlink(missing_ok=True)
        result=dict(schema='hce-gba-pc-converter-v1',identity=self.identity,maps=str(ready),work_maps=str(self.maps),files={name:sha(ready/(name+'.map')) for name in self.a.maps},converter_only=True)
        temporary=self.dest/'result.pending.json';temporary.write_text(json.dumps(result,indent=2)+'\n');temporary.replace(self.dest/'result.json')
        print(json.dumps(result,indent=2),flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source',type=Path,required=True);ap.add_argument('--tools',type=Path,required=True)
    ap.add_argument('--definitions',type=Path,required=True);ap.add_argument('--ffmpeg',type=Path,required=True)
    ap.add_argument('--out',type=Path,default=ROOT/'assets-local/pc-normalized');ap.add_argument('--maps',nargs='+',choices=NAMES,default=NAMES)
    args=ap.parse_args();args.maps=list(dict.fromkeys(args.maps));Converter(args).run()

if __name__=='__main__':main()
