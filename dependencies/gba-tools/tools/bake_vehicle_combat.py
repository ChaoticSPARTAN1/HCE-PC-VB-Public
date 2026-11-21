"""Derive mounted combat tuning from owned vehicle/weapon/projectile tags."""
import hashlib,json,math,struct,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools/bake'),str(ROOT/'tools/bake/vehicle_pipeline')]
import halo,sources,pc_source
from source_vehicle_metadata import validate_metadata

def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def floats(c,address,kind,name,count=1):
    values=struct.unpack('<'+'f'*count,c.read(address+c.fields(kind)[name],4*count))
    if any(not math.isfinite(v) for v in values):raise ValueError('Invalid source float: '+name)
    return list(values) if count>1 else values[0]

def main():
    metadata_path=sources.OUT/'vehicles/vehicles.json'
    metadata=validate_metadata(json.loads(metadata_path.read_text()))['vehicles']
    reader=pc_source.Reader();pc=reader.c;xbox=halo.Cache('bloodgulch')
    paths=[sources.PC_CAMPAIGN_MAPS/'a50.map',sources.cache_path('bloodgulch')]
    before={str(path):sha(path) for path in paths}
    weapon=pc.tag('weap',r'vehicles\wraith\wraith mortar')
    triggers=pc.block(weapon.address+pc.fields('Weapon')['triggers'],'WeaponTrigger',4)
    if len(triggers)!=1:raise ValueError('Unexpected Wraith trigger count')
    tr=triggers[0];projectile=pc.dependency(tr+pc.fields('WeaponTrigger')['projectile'])
    if not projectile or projectile.group_name!='proj':raise ValueError('Missing Wraith mortar projectile')
    damage=pc.tag('jpt!',r'vehicles\wraith\explosion')
    pilot=pc.tag('actv',r'vehicles\wraith\wraith pilot')
    w=dict(weapon=weapon.name,projectile=projectile.name,damage=damage.name,
        rounds_per_second=floats(pc,tr,'WeaponTrigger','maximum rate of fire',2),
        projectile_flags=struct.unpack('<I',pc.read(projectile.address+pc.fields('Projectile')['projectile flags'],4))[0],
        super_ballistic_range=floats(pc,pilot.address,'ActorVariant','super ballistic range'),
        bombardment_range=floats(pc,pilot.address,'ActorVariant','bombardment range'),
        speed_per_tick=floats(pc,projectile.address,'Projectile','initial velocity'),
        final_speed_per_tick=floats(pc,projectile.address,'Projectile','final velocity'),
        maximum_range=floats(pc,projectile.address,'Projectile','maximum range'),
        gravity_scale=floats(pc,projectile.address,'Projectile','air gravity scale'),
        water_gravity_scale=floats(pc,projectile.address,'Projectile','water gravity scale'),
        collision_radius=floats(pc,projectile.address,'Projectile','collision radius'),
        damage_upper=floats(pc,damage.address,'DamageEffect','damage upper bound',2),
        damage_lower=floats(pc,damage.address,'DamageEffect','damage lower bound'),
        damage_core=floats(pc,damage.address,'DamageEffect','damage aoe core radius'),
        damage_radius=floats(pc,damage.address,'DamageEffect','radius',2),
        autoaim_angle=floats(pc,weapon.address,'Weapon','autoaim angle'),
        autoaim_range=floats(pc,weapon.address,'Weapon','autoaim range'))
    attachment=pc.tag('effe',r'vehicles\wraith\effects\wraith mortar')
    events=pc.block(attachment.address+pc.fields('Effect')['events'],'EffectEvent',32)
    if len(events)!=1:raise ValueError('Unexpected mortar attachment effect events')
    w['particle_interval']=floats(pc,events[0],'EffectEvent','duration bounds',2)
    vehicle=pc.tag('vehi',pc_source.VEHI);model=pc.dependency(vehicle.address+pc.fields('Vehicle')['model'])
    ai_radii=[round(metadata[key]['vehicle']['ai_destination_radius']*256) for key in
              ('warthog','ghost','scorpion','banshee','rwarthog','turret','warthog_mp')]
    ai_radii.append(round(floats(pc,vehicle.address,'Vehicle','ai destination radius')*256))
    nodes=reader.nodes(model);world=halo.hierarchy(nodes,[(n['rotation'],n['translation'],1.) for n in nodes])
    markers=[m for m in reader.markers(model) if m['name']=='primary trigger']
    if len(markers)!=1:raise ValueError('Unexpected Wraith muzzle marker count')
    marker=markers[0];point=halo.transform_point(world[marker['node']],marker['translation'])
    w['muzzle']=[-point[1],point[2],point[0]]
    turret=[i for i,n in enumerate(nodes) if any(term in n['name'] for term in ('turret','mortar','gun'))]
    pivot=halo.transform_point(world[turret[0]],(0.,0.,0.)) if turret else (0.,0.,0.)
    w['turret_pivot']=[-pivot[1],pivot[2],pivot[0]]
    mg=xbox.tag('weap',r'vehicles\scorpion\scorpion cannon')
    mt=xbox.block(mg.address+xbox.fields('Weapon')['triggers'],'WeaponTrigger',4)
    if len(mt)!=2:raise ValueError('Unexpected Scorpion trigger count')
    sc=dict(weapon=mg.name,trigger=1,rounds_per_second=floats(xbox,mt[1],'WeaponTrigger','maximum rate of fire',2))
    automatics={}
    for key in ('ghost','warthog'):
        gun=xbox.tag('weap',metadata[key]['weapons'][0]['tag'])
        trigger=xbox.block(gun.address+xbox.fields('Weapon')['triggers'],'WeaponTrigger',4)
        if len(trigger)!=1:raise ValueError('Unexpected automatic vehicle trigger count: '+key)
        automatics[key]=dict(weapon=gun.name,rounds_per_second=floats(xbox,trigger[0],'WeaponTrigger','maximum rate of fire',2),
            acceleration_time=floats(xbox,trigger[0],'WeaponTrigger','acceleration time'),
            deceleration_time=floats(xbox,trigger[0],'WeaponTrigger','deceleration time'))
    if w['speed_per_tick']<=0 or w['maximum_range']<=0 or min(w['rounds_per_second'])<=0 or min(sc['rounds_per_second'])<=0 or min(w['particle_interval'])<=0:
        raise ValueError('Unsupported zero-speed/rate vehicle contract')
    if before!={str(path):sha(path) for path in paths}:raise ValueError('Owned caches changed during vehicle combat extraction')
    report=dict(schema='hce-gba-vehicle-combat-v1',tick_hz=30,source_caches=before,wraith=w,scorpion_secondary=sc,automatic_triggers=automatics,
                ai_destination_radius8=ai_radii,source_vehicle_metadata_sha256=sha(metadata_path))
    out=sources.OUT/'vehicles/combat.json';out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))

if __name__=='__main__':main()
