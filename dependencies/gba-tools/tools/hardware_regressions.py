"""Exercise the UI/input paths behind the November 2 hardware findings.

Run under the project's exclusive emulator validation runner with a frozen ROM:
    python -B tools/hardware_regressions.py custom --maps bloodgulch timberland
    python -B tools/hardware_regressions.py radial
    python -B tools/hardware_regressions.py ammo --weapons 6

Custom vehicle settings and sandbox settings are changed with menu keys only.
The ammo boundary fixture explicitly writes starting inventory and silences bot
target acquisition; it never grants health, fakes shots or accepts player death.
All breakpoints observe real code reached by ordinary held/pressed input.
Images are evidence for visual review, not an automatic claim of visual fidelity.
"""
import argparse
import collections
import hashlib
import json
import math
import re
import struct
import time

import mgba_harness as h

WEAPONS=('pistol','assault_rifle','sniper_rifle','rocket_launcher','needler',
         'plasma_rifle','shotgun','plasma_pistol','fuel_rod','flamethrower')
PROFILE_LAYOUT=21
PROFILE_SANDBOX=28
SRAM_SANDBOX=0x0E001020
QUICK_ROWS=(0,2,3,4,5,6,7,8,9,10,11)
CUSTOM_OUTDOORS={'bloodgulch','sidewinder','dangercanyon','icefields','timberland','gephyrophobia','deathisland','infinity'}


def u8(s,address):return s.g.read(address,1)[0]


def player(s):
    raw=s.g.read(s.sym['act'],96)
    return dict(alive=bool(raw[34]),health=struct.unpack_from('<h',raw,30)[0],
                deaths=struct.unpack_from('<h',raw,80)[0],weapon=list(raw[40:42]),
                mag=list(struct.unpack_from('<2h',raw,42)),reserve=list(struct.unpack_from('<2h',raw,46)),
                cur=raw[50],frags=raw[51],plasmas=raw[52],cooldown=struct.unpack_from('<h',raw,54)[0],
                reload=struct.unpack_from('<h',raw,56)[0],nade_type=raw[92])


class UI:
    """Known focus tracked from a fresh boot; never write MatchSetup/profile."""
    def __init__(self,s):
        self.s=s;self.main=1;self.settings=0;self.quick=11
        self.quality_menu = 'dbg_quality_preset' in s.sym
        h.title_past(s)
        s.layout='HALO' if u8(s,s.sym['profile']+PROFILE_LAYOUT)==0 else 'CLASSIC'

    def tap(self,key,count=1):
        for _ in range(count):self.s.tap(key,hold=.12,after=.15)

    def choose_main(self,row):
        self.tap('DOWN',(row-self.main)%6);self.main=row;self.tap('A')

    def settings_page(self,row):
        self.choose_main(3)
        actual = row + 1 if self.quality_menu else row
        self.tap('DOWN',(actual-self.settings)%(5 if self.quality_menu else 4));self.settings=actual;self.tap('A')

    def settings_back(self):
        self.tap('B');self.tap('B')

    def layout(self,name):
        self.settings_page(1)
        want=0 if name=='HALO' else 1
        if u8(self.s,self.s.sym['profile']+PROFILE_LAYOUT)!=want:self.tap('RIGHT')
        if u8(self.s,self.s.sym['profile']+PROFILE_LAYOUT)!=want:raise AssertionError('Controls layout did not change through UI')
        self.settings_back();self.s.layout=name

    def open_quick(self):
        self.choose_main(1);self.quick=11

    def quick_row(self,row):
        i=QUICK_ROWS.index(self.quick);j=QUICK_ROWS.index(row)
        self.tap('DOWN',(j-i)%len(QUICK_ROWS));self.quick=row

    def map(self,index,count):
        self.quick_row(0)
        current=u8(self.s,self.s.sym['setup']+6)
        right=(index-current)%count;left=(current-index)%count
        self.tap('RIGHT' if right<=left else 'LEFT',min(right,left))
        if u8(self.s,self.s.sym['setup']+6)!=index:raise AssertionError('Map UI did not choose requested map')

    def weapon(self,weapon):
        self.quick_row(5)
        for _ in range(12):
            if u8(self.s,self.s.sym['setup']+4)==weapon:return
            self.tap('RIGHT')
        raise AssertionError('Could not choose weapon through Quick Battle UI')

    def custom_one_each(self,capture=False):
        self.quick_row(7);self.tap('A')
        # vehicle_options opens at SIDE row 0 / red, and RIGHT changes SIDE.
        for side in range(2):
            if side:self.tap('UP',8);self.tap('RIGHT')
            self.tap('DOWN')
            current=u8(self.s,self.s.sym['setup']+9+side)
            self.tap('RIGHT',(8-current)%9)
            self.tap('DOWN')
            for kind in range(7):
                # Counts clamp at zero; no debug writes or source-slot filtering.
                self.tap('LEFT',4);self.tap('RIGHT')
                if kind<6:self.tap('DOWN')
        if capture:self.s.shot('hardware-custom-vehicle-options')
        self.tap('A')
        got=self.vehicle_settings()
        if got!=dict(sets=[8,8],counts=[[1]*6,[1]*6],wraith=[1,1]):
            raise AssertionError('Custom options failed to survive menu close: '+json.dumps(got))

    def vehicle_settings(self):
        raw=self.s.g.read(self.s.sym['setup']+9,17)
        return dict(sets=list(raw[:2]),counts=[list(raw[2:8]),list(raw[8:14])],wraith=list(raw[15:17]))

    def vehicle_set(self,value):
        self.quick_row(7);self.tap('A');self.tap('DOWN')
        current=u8(self.s,self.s.sym['setup']+9)
        self.tap('RIGHT',(value-current)%9)
        self.tap('UP');self.tap('RIGHT');self.tap('DOWN')
        current=u8(self.s,self.s.sym['setup']+10)
        self.tap('RIGHT',(value-current)%9);self.tap('A')

    def launch(self):
        h.press_start(self.s)
        if not h.in_match(self.s):raise AssertionError('Match did not start from real Quick Battle UI')

    def leave(self):
        h.leave_match(self.s)
        if h.in_match(self.s):raise AssertionError('Could not quit match')


def map_keys():return [row['map'] for row in json.loads((h.GEN/'map_pack.json').read_text())['maps']]


def vehicles_by_team(s,index):
    pointer=s.u32s('veh_places',1,index*4)[0]
    count=u8(s,s.sym['veh_nplaces']+index)
    places=s.g.read(pointer,count*12) if pointer else b''
    rows=[];counts=collections.Counter()
    for i in range(h.vehicle_count(s)):
        v=h.vehicle(s,i);p=v['place']
        if not 0<=p<count:raise AssertionError('Spawned vehicle has invalid source placement index')
        team=places[p*12+9];typ=v['type']
        if typ=='warthog_mp':typ='warthog'
        if v['alive']:counts[(team,typ)]+=1
        rows.append(dict(index=i,team=team,**v))
    return counts,rows


def custom_telemetry(s):
    """One read-only sample at the existing post-spawn check; no benchmark."""
    profile=s.profile();quality={}
    if 'profile' in s.sym:
        raw=s.g.read(s.sym['profile'],28)
        quality.update(view_scale=raw[h.PROFILE_OFF['view_scale']],
                       ground_detail=raw[h.PROFILE_OFF['ground_detail']],
                       vehicle_detail=raw[25])  # PlayerProfile.vehicle_detail; existing render-fixture ABI.
    if 'render_width' in s.sym and 'render_height' in s.sym:
        quality['world_view_size']=[struct.unpack('<i',s.g.read(s.sym['render_width'],4))[0],
                                    struct.unpack('<i',s.g.read(s.sym['render_height'],4))[0]]
    if 'map_id' in s.sym:quality['actual_map_index']=u8(s,s.sym['map_id'])
    return dict(profile=profile,quality=quality,simulation_tick=s.u32s('tick',1)[0],
                vblank_count=s.u32s('vblank_count',1)[0],window_has_fps=profile.get('fps_x10',0)>0,
                stage='single immediate post-spawn/count-check emulator sample',
                qualification='No added settling interval, fixed camera, repeated samples or physical-hardware timing measurement; the profiler window may be incomplete or retain an earlier window.')


def custom(maps):
    s=h.Session();out={};ok=True
    try:
        ui=UI(s);ui.layout('HALO');ui.open_quick()
        keys=map_keys();ui.map(keys.index('bloodgulch'),len(keys));ui.custom_one_each()
        # Leave and re-enter setup before launching: settings must survive real flow.
        ui.tap('B');ui.open_quick();saved=ui.vehicle_settings()
        outdoor_expected={(team,kind):1 for team in (0,1) for kind in ('warthog','ghost','scorpion','rwarthog','banshee','turret','wraith')}
        for name in maps or keys:
            ui.map(keys.index(name),len(keys));ui.launch()
            counts,rows=vehicles_by_team(s,keys.index(name));state=player(s)
            expected=outdoor_expected if name in CUSTOM_OUTDOORS else {}
            good=dict(counts)==expected and state['alive'] and ui.vehicle_settings()==saved
            out[name]=dict(ok=good,counts={str(k):v for k,v in counts.items()},expected={str(k):v for k,v in expected.items()},
                           policy='all seven custom types per team on outdoor maps; indoor/small maps excluded',
                           settings=saved,player=state,vehicles=rows,telemetry=custom_telemetry(s))
            s.shot('hardware-custom-'+name);ok &= good
            print(name,'PASS' if good else 'FAIL',json.dumps(out[name]['counts']),flush=True)
            (h.SHOTS/'hardware-custom.json').write_text(json.dumps(out,indent=2)+'\n')
            ui.leave();ui.open_quick()
    finally:s.close()
    return ok,out


def trace(s,ticks,keys=(),alternating=False,extra=None,controller=None,voices=False,viewmodel=False,timeout=180,actions=False):
    """Trace real local shot/audio calls and every simulation boundary."""
    # GCC can split the shared implementation and make audio_play() jump past
    # the audio_play_owner() wrapper. Its .part.0 retains the same r0..r3 ABI;
    # observing that implementation sees each accepted sample exactly once.
    audio_name=next((name for name in ('audio_play_owner.part.0','audio_play_owner','audio_play') if name in s.sym),None)
    if audio_name is None:raise AssertionError('No sample-playback implementation symbol in candidate')
    points={'sim_tick':s.sym['sim_tick']&~1,'shot_visual':s.sym['shot_visual']&~1,audio_name:s.sym[audio_name]&~1}
    missing=[name for name in extra or () if name not in s.sym]
    if extra:points.update({name:s.sym[name]&~1 for name in extra if name in s.sym})
    reverse={address:name for name,address in points.items()}
    result=dict(states=[],shots=[],audio=[],extra=[],observers=list(points),missing_observers=missing);first=None
    committed={}
    s.keys(list(keys));deadline=time.monotonic()+timeout
    for address in reverse:
        if s.g.cmd(b'Z0,%x,2'%address)!=b'OK':raise RuntimeError('Cannot set observer breakpoint')
    try:
        while time.monotonic()<deadline:
            s.g.s.sendall(b'$c#63');s.g._read_packet();s.g.running=False
            regs=struct.unpack('<16I',bytes.fromhex(s.g.cmd(b'g').decode())[:64]);pc=regs[15]&~1
            if pc not in reverse:raise RuntimeError('Unexpected observer PC: %x'%pc)
            tick=s.u32s('tick',1)[0];name=reverse[pc]
            if name=='sim_tick':
                if first is None:first=tick
                state=player(s);state.update(tick=tick-first,shots=len(result['shots']))
                if voices:
                    raw=s.g.read(s.sym['voice'],4*24)
                    state['voices']=[dict(slot=i,owner=raw[i*24+17],event=struct.unpack_from('<H',raw,i*24+18)[0]) for i in range(4) if struct.unpack_from('<I',raw,i*24)[0]]
                if actions:
                    state['melee_visual']=u8(s,s.sym['avis']+2)
                    raw=s.g.read(s.sym['proj'],h.MAX_PROJ*h.PROJ_SIZE)
                    state['local_grenades']=[dict(slot=i,type=raw[i*h.PROJ_SIZE+24],life=struct.unpack_from('<h',raw,i*h.PROJ_SIZE+28)[0])
                        for i in range(h.MAX_PROJ) if raw[i*h.PROJ_SIZE+24] in (4,5) and raw[i*h.PROJ_SIZE+25]==0 and struct.unpack_from('<h',raw,i*h.PROJ_SIZE+28)[0]>0]
                if viewmodel:
                    source=s.u32s('dbg_vm_last_src',1)[0];words=s.u16('dbg_vm_last_words');key=(source,words)
                    if key not in committed:
                        valid=0x08000000<=source<0x0A000000 and 0<words*4<=512*32
                        committed[key]=bool(valid and s.g.read(source,words*4)==s.g.read(0x06014000,words*4))
                    raw=s.g.read(s.sym['avis'],14)
                    state['viewmodel']=dict(source=source,words=words,uploaded_bytes_match=committed[key],
                        loaded_weapon=struct.unpack('<i',s.g.read(s.sym['loaded_weapon'],4))[0],
                        wanted_frame=struct.unpack('<i',s.g.read(s.sym['loaded_frame'],4))[0],
                        reload_phase=raw[11],reload_age=raw[12],reload_empty=raw[13],
                        unsafe_uploads=s.u16('dbg_vm_unsafe_uploads'),dropped_objects=s.u16('dbg_oam_dropped'))
                result['states'].append(state)
                if not state['alive']:raise AssertionError('Player died during isolated test; never count death as firing proof')
                if tick-first>=ticks:break
                if alternating:s.keys(list(keys) if (tick-first)//5%2==0 else [])
                if controller and controller(s,state,result) is True:break
            elif first is not None:
                if name=='shot_visual' and regs[0]==s.sym['act']:result['shots'].append(tick-first)
                elif name==audio_name:result['audio'].append(dict(tick=tick-first,event=regs[0],owner=regs[3] if audio_name.startswith('audio_play_owner') else None))
                elif name!='shot_visual':result['extra'].append(dict(tick=tick-first,function=name,r0=regs[0],r1=regs[1]))
            s.g.cmd(b'z0,%x,2'%pc);s.g.cmd(b's');s.g.cmd(b'Z0,%x,2'%pc)
        else:raise RuntimeError('Observer did not advance the requested simulation ticks')
    finally:
        for address in reverse:s.g.cmd(b'z0,%x,2'%address)
        s.keys([])
    return result


def boundary_inventory(s,weapon,mag,reserve):
    """Explicit starting-state fixture; subsequent fire/reload uses real input."""
    s.keys([]);s.run(.3)
    base=s.sym['act']
    s.g.write(base+40,bytes((weapon,255)))
    s.g.write(base+42,struct.pack('<4h',mag,0,reserve,0));s.g.write(base+50,b'\0')
    s.g.write(base+54,struct.pack('<4h',0,0,0,0))
    s.g.write(base+66,struct.pack('<3h',0,0,0));s.g.write(base+75,b'\0\0')


def clear_inventory_pose(s,map_name='beavercreek'):
    """Use a source NAV floor away from pickups so Use means reload, not pickup."""
    text=(h.GEN/('map_'+map_name+'.c')).read_text()
    raw=re.search(r'\b'+re.escape(map_name)+r'_nav_nodes\[\d+\]\s*=\s*\{([^}]+)',text,re.S)
    if not raw:raise AssertionError('Missing frozen source navigation points')
    values=list(map(int,re.findall(r'-?\d+',raw[1])));nodes=list(zip(*[iter(values)]*3))
    pickups=[row for row in h.pickups(s) if row['present'] and row['kind']<10]
    current=h.actor_full(s,0)
    nodes.sort(key=lambda point:(point[0]-current['x']*256)**2+(point[2]-current['z']*256)**2)
    for x,y,z in nodes:
        if any(math.dist((x/256,y/256,z/256),(row['x'],row['y'],row['z']))<2.5 for row in pickups):continue
        h.place(s,0,x/256,(y+51)/256,z/256,current['yaw'],3);s.run(.8);h.unplace(s,0)
        if not player(s)['alive']:raise AssertionError('Player died while settling on clear source NAV floor')
        return dict(source_nav8=[x,y,z],minimum_pickup_clearance=2.5)
    raise AssertionError('No source NAV floor clears all weapon pickups')


def ammo(weapons):
    s=h.Session();out={};ok=True
    try:
        ui=UI(s);ui.layout('HALO');ui.open_quick();keys=map_keys();ui.map(keys.index('beavercreek'),len(keys));ui.launch()
        s.u16('dbg_passive',1)  # fixture isolates ammo from enemy target acquisition
        fixture_pose=clear_inventory_pose(s)
        for weapon in weapons:
            boundary_inventory(s,weapon,0,0)
            result=trace(s,75,('R',),alternating=True)
            valid=not result['shots'] and all(min(row['mag']+row['reserve'])>=0 and row['alive'] for row in result['states'])
            result.update(ok=valid,fixture='empty loaded and reserve; actual R edges, no health writes',fixture_pose=fixture_pose)
            out[WEAPONS[weapon]+'-empty']=result;ok &= valid
            print(WEAPONS[weapon],'empty', 'PASS' if valid else 'FAIL',len(result['shots']),flush=True)
            (h.SHOTS/'hardware-ammo.json').write_text(json.dumps(out,indent=2)+'\n')
        boundary_inventory(s,6,0,2)
        result=trace(s,150,('R',),alternating=True)
        end=player(s);total=end['mag'][0]+end['reserve'][0]+len(result['shots'])
        valid=len(result['shots'])<=2 and total==2 and all(min(row['mag']+row['reserve'])>=0 and row['mag'][0]+row['reserve'][0]+row['shots']==2 for row in result['states'])
        result.update(ok=valid,final=end,rounds_accounted=total,fixture='two reserve shells; real R press/release edges while shell reloads',fixture_pose=fixture_pose)
        out['shotgun-two-shell-conservation']=result;ok &= valid
        print('shotgun conservation','PASS' if valid else 'FAIL',len(result['shots']),flush=True)
        (h.SHOTS/'hardware-ammo.json').write_text(json.dumps(out,indent=2)+'\n')
    finally:s.close()
    return ok,out


def shotgun_frame_sources(s):
    """Source address/size for each compiled, sparse OBJ frame, not a mock."""
    frames={}
    for frame in range(27):
        key=6*27+frame
        first=struct.unpack('<H',s.g.read(s.sym['vm_frame_first']+key*2,2))[0]
        count=u8(s,s.sym['vm_frame_count']+key)
        cells=struct.unpack('<%dh'%(count*6),s.g.read(s.sym['vm_shotgun_cells']+first*12,count*12)) if count else ()
        if not count:continue
        begin=cells[4];end=max(cells[i*6+4]+cells[i*6+5] for i in range(count))
        frames[frame]=(s.sym['vm_shotgun_tiles']+begin*32,(end-begin)*8)
    return frames


def reloadframes():
    s=h.Session();out={};ok=True
    try:
        if 'vm_shotgun_reload_frames' not in s.sym:raise AssertionError('This candidate has no source shotgun reload frames')
        ui=UI(s);ui.layout('HALO');ui.open_quick();maps=map_keys();ui.map(maps.index('beavercreek'),len(maps));ui.weapon(6);ui.launch();s.u16('dbg_passive',1);fixture_pose=clear_inventory_pose(s)
        sources=shotgun_frame_sources(s)
        for label,mag,exit_phase,exit_frames in (('empty',0,3,range(19,23)),('partial',3,4,range(23,27))):
            boundary_inventory(s,6,mag,2)
            request={}
            def controller(s,state,result):
                if label=='partial' and not request:
                    request['tick']=state['tick']
                    s.g.write(s.sym['dbg_tap_mask'],struct.pack('<H',h.KEYS['START']));s.g.write(s.sym['dbg_tap_ticks'],struct.pack('<H',2))
            result=trace(s,110,controller=controller,viewmodel=True)
            phases={row['viewmodel']['reload_phase'] for row in result['states']}
            committed={(row['viewmodel']['source'],row['viewmodel']['words']) for row in result['states'] if row['viewmodel']['loaded_weapon']==6}
            shown=[frame for frame,source in sources.items() if source in committed]
            uploads_ok=all(row['viewmodel']['uploaded_bytes_match'] and not row['viewmodel']['unsafe_uploads'] and not row['viewmodel']['dropped_objects'] for row in result['states'])
            final=player(s)
            good={1,2,exit_phase}<=phases and any(f in shown for f in range(11,15)) and any(f in shown for f in range(15,19)) and any(f in shown for f in exit_frames) and uploads_ok and final['mag'][0]==mag+2 and final['reserve'][0]==0 and not result['shots']
            result.update(ok=bool(good),observed_phases=sorted(phases),actual_committed_frames=shown,final=final,
                          source_uploads_match=uploads_ok,fixture='empty auto reload / partial real START tap, two reserve shells, source OBJ pointer and VRAM verification',fixture_pose=fixture_pose)
            out[label]=result;ok &= bool(good)
            print('shotgun',label,'source reload frames','PASS' if good else 'FAIL','phases',sorted(phases),'committed',shown,flush=True)
            (h.SHOTS/'hardware-reloadframes.json').write_text(json.dumps(out,indent=2)+'\n')
    finally:s.close()
    return ok,out


def interrupts():
    """Real key edges interrupt an automatically entered source reload stage."""
    s=h.Session();out={};ok=True
    try:
        if 'audio_play_owner' not in s.sym:raise AssertionError('This candidate lacks owner-tagged reload cancellation; run this mode after that fix')
        ui=UI(s);ui.layout('HALO');ui.open_quick();maps=map_keys();ui.map(maps.index('beavercreek'),len(maps));ui.launch();s.u16('dbg_passive',1);fixture_pose=clear_inventory_pose(s)
        events=list(json.loads((h.GEN/'sfx_report.json').read_text())['events'])
        for weapon in (1,6):
            reload_event=events.index('reload_'+WEAPONS[weapon])
            for action,key in (('melee','B'),('grenade','L'),('swap','SELECT')):
                rounds=60 if weapon==1 else 4
                boundary_inventory(s,weapon,0,rounds)
                # Secondary inventory/grenade stock is explicit fixture state.
                # Pressing the action, not writing its command/state, must cancel.
                base=s.sym['act'];s.g.write(base+41,b'\0');s.g.write(base+44,struct.pack('<h',12));s.g.write(base+48,struct.pack('<h',48));s.g.write(base+51,b'\x01\x00')
                request={}
                def controller(s,state,result):
                    if not request and state['reload']>0:
                        request['tick']=state['tick'];request['before']=state
                        s.g.write(s.sym['dbg_tap_mask'],struct.pack('<H',h.KEYS[key]))
                        s.g.write(s.sym['dbg_tap_ticks'],struct.pack('<H',2))
                    # Stop only after the real action is accepted. This keeps
                    # later fixture cases outside this grenade's blast timer.
                    if request and state['tick']>request['tick'] and state['reload']==0:
                        return state['cur']==1 if action=='swap' else bool(state['frags']==0 and state['local_grenades']) if action=='grenade' else bool(state['cooldown']>0 and state['melee_visual'])
                result=trace(s,36,controller=controller,voices=True,actions=True,
                             extra=('do_melee',) if action=='melee' else ('fire_projectile_yaw',) if action=='grenade' else None)
                accepted=[row for row in result['states'] if request and row['tick']>request['tick'] and row['reload']==0 and
                          (row['cur']==1 if action=='swap' else row['frags']==0 if action=='grenade' else row['cooldown']>0)]
                first=accepted[0] if accepted else None
                preserved=bool(first and first['mag'][0]==0 and first['reserve'][0]==rounds)
                silent=bool(first is not None and not any(v['owner']==1 and v['event']==reload_event for v in first['voices']))
                if action=='grenade':
                    previous={row['slot']:row for row in request.get('before',{}).get('local_grenades',[])}
                    new_grenades=[row for row in first['local_grenades'] if row['slot'] not in previous or row['life']>previous[row['slot']]['life']] if first else []
                    called=any(row['function']=='fire_projectile_yaw' and row['r0']==s.sym['act'] and row['r1'] in (4,5) for row in result['extra'])
                    result['grenade_projectile_proof']=dict(new_local_projectiles=new_grenades,helper_call_observed=called)
                    action_proof=bool(first and first['frags']==request['before']['frags']-1 and new_grenades and
                                      any(row['event']==events.index('frag_throw') for row in result['audio']))
                elif action=='melee':
                    source=json.loads((h.GEN/'sfx_report.json').read_text()).get('weapon_actions')
                    if source:
                        binding=source['weapons'][weapon]['actions']['melee'];expected_melee=events.index(binding['event'])
                        if 'weapon_action_sfx' in s.sym:
                            compiled=struct.unpack('<h',s.g.read(s.sym['weapon_action_sfx']+(weapon*2+1)*2,2))[0]
                            if compiled!=expected_melee:raise AssertionError('Compiled per-weapon melee cue differs from frozen source receipt')
                        expected_melee_events=(expected_melee,)
                    else:expected_melee_events=(events.index('melee'),events.index('melee_hit'))
                    result['expected_melee_events']=list(expected_melee_events)
                    action_proof=bool(first and first['melee_visual'] and any(row['event'] in expected_melee_events for row in result['audio']))
                else:action_proof=bool(first and first['cur']==1 and request['before']['cur']==0)
                good=bool(request and first and preserved and silent and action_proof and not result['shots'])
                result.update(ok=good,request=request,first_accepted=first,ammo_preserved=preserved,owned_reload_stopped=silent,
                              actual_action_proof=action_proof,fixture='starting inventory only; real two-input-frame button tap after source reload timer becomes active',fixture_pose=fixture_pose)
                out[WEAPONS[weapon]+'-'+action]=result;ok &= good
                print(WEAPONS[weapon],action,'PASS' if good else 'FAIL',flush=True)
                (h.SHOTS/'hardware-interrupts.json').write_text(json.dumps(out,indent=2)+'\n')
    finally:s.close()
    return ok,out


def radial_action(s,directions):
    before=s.u32s('tick',1)[0]
    s.keys(['SELECT',*directions])
    for _ in range(40):
        s.run(.5)
        if s.u16('radial_open'):break
    else:raise AssertionError('Radial did not open through SELECT+direction input')
    s.keys([])
    for _ in range(40):
        s.run(.5)
        if not s.u16('radial_open') and s.u32s('tick',1)[0]>before:return
    raise AssertionError('Radial action did not release')


def c_string(s,address):
    if not 0x08000000<=address<0x0A000000:return ''
    return s.g.read(address,48).split(b'\0',1)[0].decode('ascii',errors='replace')


def settings_table(s):
    quality='dbg_quality_preset' in s.sym
    for name,address in s.sym.items():
        if name.startswith(('st.','items.')):
            count=5 if quality else 4
            values=[c_string(s,pointer) for pointer in struct.unpack('<%dI'%count,s.g.read(address,count*4))]
            # New QUALITY row is dynamic; the compiled first pointer is NULL.
            # Native qualityperf separately verifies its rendered label/value.
            if quality and values==['','PLAYER PROFILE','CONTROLS','PERFORMANCE','SANDBOX']:
                return ['QUALITY',*values[1:]]
            if not quality and values[:2]==['PLAYER PROFILE','CONTROLS']:return values
    raise AssertionError('Cannot locate compiled settings table for duplicate-Credits check')


def radial():
    s=h.Session();out={};ok=True
    try:
        ui=UI(s);ui.layout('HALO')
        labels=settings_table(s);out['settings_labels']=labels
        if labels!=(['QUALITY','PLAYER PROFILE','CONTROLS','PERFORMANCE','SANDBOX'] if ui.quality_menu else ['PLAYER PROFILE','CONTROLS','PERFORMANCE','SANDBOX']):raise AssertionError('Settings has wrong entries or duplicate Credits')
        ui.settings_page(3)
        if not u8(s,s.sym['profile']+PROFILE_SANDBOX):ui.tap('RIGHT')
        ui.settings_back()
        enabled=u8(s,s.sym['profile']+PROFILE_SANDBOX)==1 and u8(s,SRAM_SANDBOX)==1
        ui.settings_page(3);s.shot('hardware-sandbox-settings');ui.settings_back()
        if not enabled:raise AssertionError('Sandbox setting did not save to SRAM')
        ui.open_quick();keys=map_keys();ui.map(keys.index('beavercreek'),len(keys));ui.launch();s.u16('dbg_passive',1)
        tuning=h.tuning();cycles=[]
        initial=player(s)['weapon'][player(s)['cur']]
        for index in range(10):
            radial_action(s,('UP','LEFT'));state=player(s);slot=state['cur'];weapon=state['weapon'][slot]
            expected=(initial+index+1)%10
            reserve=0 if tuning['TW_RESMAX_%d'%weapon]<0 else tuning['TW_RESSTART_%d'%weapon]
            good=weapon==expected and state['mag'][slot]==tuning['TW_MAG_%d'%weapon] and state['reserve'][slot]==reserve and state['alive']
            cycles.append(dict(ok=good,expected_weapon=expected,expected_reserve=reserve,state=state));ok &= good
            print('radial weapon',WEAPONS[weapon],'PASS' if good else 'FAIL',flush=True)
        out['cycle']=cycles
        # Selection must work even with zero stock. No grenade inventory is injected.
        before=player(s)['nade_type'];radial_action(s,('UP','RIGHT'));one=player(s)['nade_type']
        radial_action(s,('UP','RIGHT'));two=player(s)['nade_type']
        out['grenade_selector']=dict(ok=one==(before^1) and two==before,types=[before,one,two])
        ok &= out['grenade_selector']['ok']
        ui.leave();ui.settings_page(3);ui.tap('LEFT');ui.settings_back()
        disabled=u8(s,s.sym['profile']+PROFILE_SANDBOX)==0 and u8(s,SRAM_SANDBOX)==2
        out['saved_toggle']=dict(ok=enabled and disabled,on_saved=enabled,off_saved=disabled);ok &= enabled and disabled
        ui.open_quick();ui.launch();s.u16('dbg_passive',1)
        before=player(s);radial_action(s,('UP','LEFT'));after=player(s)
        off_works=bool(u8(s,s.sym['paused']) and before['weapon']==after['weapon'] and before['cur']==after['cur'])
        out['disabled_wedge']=dict(ok=off_works,paused=bool(u8(s,s.sym['paused'])),before=before,after=after);ok &= off_works
    finally:
        (h.SHOTS/'hardware-radial.json').write_text(json.dumps(out,indent=2)+'\n');s.close()
    return ok,out


def board_with_input(s,index):
    """Entry position is a fixture; seating must happen through the Use action."""
    v=h.vehicle(s,index)
    px,py,pz=h.vehicle_local8(s,v,h.VEH_ENTER[v['type']][0])
    h.place(s,0,px,py+.3,pz,v['yaw'],3);s.run(.6);h.unplace(s,0)
    if not player(s)['alive']:raise AssertionError('Player died before real boarding input')
    if s.layout=='HALO':h.tick_tap(s,'START',2,after=.5)
    else:radial_action(s,('DOWN','LEFT'))
    actual=h.riding(s);seat=u8(s,s.sym['actor_seat'])
    if actual!=index or seat!=0:raise AssertionError('Use input did not board requested driver seat: '+json.dumps(dict(requested=index,actual=actual,seat=seat)))


def tankmg():
    out={};ok=True
    for layout,keys in (('HALO',('L',)),('CLASSIC',('L','R'))):
        s=h.Session()
        try:
            ui=UI(s);ui.layout(layout);ui.open_quick()
            maps=map_keys();ui.map(maps.index('bloodgulch'),len(maps));ui.vehicle_set(4);ui.launch();s.u16('dbg_passive',1)
            index=next(i for i in range(h.vehicle_count(s)) if h.vehicle(s,i)['type']=='scorpion')
            board_with_input(s,index)
            result=trace(s,60,keys,extra=('fire_hitscan',),timeout=150)
            hits=[row['tick'] for row in result['extra'] if row['function']=='fire_hitscan' and row['r1']==s.sym['veh_tankmg']]
            events=list(json.loads((h.GEN/'sfx_report.json').read_text())['events'])
            event=events.index('vehicle_scorpion_fire_1')
            sounds=[row['tick'] for row in result['audio'] if row['event']==event]
            good=len(hits)==30 and hits==sounds and all(b-a==2 for a,b in zip(hits,hits[1:])) and h.riding(s)==index
            result.update(ok=good,vehicle=index,actual_hitscan_ticks=hits,source_audio_ticks=sounds,
                          fixture='actual vehicle-set menu; source entry-position fixture; Use input boards; held physical-layout buttons fire')
            out[layout]=result;ok &= good
            print(layout,'held tank MG','PASS' if good else 'FAIL',len(hits),'hits',len(sounds),'audio requests',flush=True)
            (h.SHOTS/'hardware-tankmg.json').write_text(json.dumps(out,indent=2)+'\n')
        finally:s.close()
    return ok,out


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('custom','ammo','radial','tankmg','interrupts','reloadframes'))
    parser.add_argument('--maps',nargs='*')
    parser.add_argument('--weapons',nargs='+',type=int,default=list(range(10)),choices=range(10))
    args=parser.parse_args(argv)
    if args.maps and any(name not in map_keys() for name in args.maps):parser.error('Unknown map key')
    result=dict(mode=args.mode,rom=str(h.ROM),rom_sha256=hashlib.sha256(h.ROM.read_bytes()).hexdigest(),physical_hardware=False)
    try:
        ok,data=custom(args.maps) if args.mode=='custom' else ammo(args.weapons) if args.mode=='ammo' else tankmg() if args.mode=='tankmg' else interrupts() if args.mode=='interrupts' else reloadframes() if args.mode=='reloadframes' else radial()
        result.update(ok=bool(ok),results=data)
    except Exception as error:
        result.update(ok=False,error=repr(error));raise
    finally:
        h.SHOTS.mkdir(parents=True,exist_ok=True)
        (h.SHOTS/('hardware-'+args.mode+'-result.json')).write_text(json.dumps(result,indent=2)+'\n')
    return 0 if result['ok'] else 1


if __name__=='__main__':raise SystemExit(main())
