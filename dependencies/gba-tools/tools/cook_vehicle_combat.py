"""Cook private source combat contracts to runtime constants; no fallback tuning."""
import hashlib,json,math,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BAKED=Path(os.environ.get('HCE_GBA_BAKED_OUT',ROOT/'assets-local/baked'))
GEN=ROOT/'build/gen'

def particle_motion(metadata):
    """Fixed-point, still-air point-physics coefficients from the source tags.

    Drag depends on medium density and particle radius. The runtime adjusts the
    base-radius coefficient as the trail's authored radius animation grows.
    Weather currents remain outside this bounded particle renderer.
    """
    result=[[0,0,0,0] for _ in range(6)]
    for kind,row in enumerate(metadata['source']['mortar_particles'],1):
        p=row['point_physics'];radius=metadata['params'][kind][3]/256
        if radius<=0 or p['mass scale']<0:raise ValueError('Invalid source particle radius/mass')
        values=[]
        for medium,density in (('air',.0011),('water',1.)):
            mass=p['mass scale']+density*118613.34
            drag=min(1,max(0,p[medium+' friction']/(30*mass*radius))) if mass else int(p[medium+' friction']!=0)
            gravity=0 if p['flags']&32 else .0035651792*p[medium+' gravity scale']*256*256
            values.extend((round(gravity),round(drag*65536)))
        result[kind]=values
    return result

def constants(report):
    if report.get('schema')!='hce-gba-vehicle-combat-v1' or report.get('tick_hz')!=30:raise ValueError('Missing source vehicle combat contract')
    w=report['wraith'];mg=report['scorpion_secondary']
    if min(w['rounds_per_second'])<=0 or min(mg['rounds_per_second'])<=0 or w['speed_per_tick']<=0:raise ValueError('Invalid vehicle trigger rate')
    gravity=9.78/3.048/(30*30)*4096
    result=dict(VMORTAR_SPEED12=round(w['speed_per_tick']*4096),VMORTAR_LIFE=round(w['maximum_range']/w['speed_per_tick']),
        VMORTAR_GRAVITY12=round(gravity*w['gravity_scale']),VMORTAR_WATER_GRAVITY12=round(gravity*w['water_gravity_scale']),
        VMORTAR_REFIRE4=round(120/max(w['rounds_per_second'])),VMORTAR_DAMAGE_HI=round(sum(w['damage_upper'])/2*4/3),
        VMORTAR_DAMAGE_LO=round(w['damage_lower']*4/3),VMORTAR_CORE8=round(w['damage_core']*256),
        VMORTAR_RADIUS8=round(w['damage_radius'][1]*256),VMORTAR_COLLISION8=round(w['collision_radius']*256),
        VMORTAR_BALLISTIC=int(bool(w['projectile_flags']&2)),VMORTAR_SUPER_RANGE8=round(w['super_ballistic_range']*256),
        VMORTAR_AUTOAIM=round(w['autoaim_angle']*65536/(2*math.pi)),VMORTAR_RANGE8=round(w['autoaim_range']*256),
        VMORTAR_EMIT_Q16=round(65536/(sum(w['particle_interval'])/2*30)),
        VTANKMG_REFIRE=round(30/max(mg['rounds_per_second'])))
    for key,trigger in report['automatic_triggers'].items():
        prefix='V'+key.upper()
        if min(trigger['rounds_per_second'])<=0:raise ValueError('Invalid automatic vehicle rate')
        result.update({prefix+'_REFIRE_MIN4':round(120/min(trigger['rounds_per_second'])),prefix+'_REFIRE_MAX4':round(120/max(trigger['rounds_per_second'])),
                       prefix+'_ACCEL_TICKS':round(30*trigger['acceleration_time']),prefix+'_DECEL_TICKS':round(30*trigger['deceleration_time'])})
    for name,values in (('VMORTAR_MUZZLE8',w['muzzle']),('VMORTAR_PIVOT8',w['turret_pivot'])):
        result[name]=[round(v*256) for v in values]
    if not 0<result['VMORTAR_LIFE']<=32767 or not 0<result['VTANKMG_REFIRE']<=255:raise ValueError('Vehicle combat exceeds runtime integer bounds')
    return result

def main():
    path=BAKED/'vehicles/combat.json';report=json.loads(path.read_text());values=constants(report)
    lines=['#pragma once','// Generated from owned source tags. Input SHA-256 '+hashlib.sha256(path.read_bytes()).hexdigest()]
    for name,value in values.items():lines.append('#define '+name+' '+(', '.join(map(str,value)) if isinstance(value,list) else str(value)))
    radii=report['ai_destination_radius8']
    if len(radii)!=8 or any(type(value)is not int or not 0<=value<=32767 for value in radii):raise ValueError('Invalid source AI destination radii')
    lines.append('static const short vehicle_ai_destination8[8] = {'+','.join(map(str,radii))+'};')
    GEN.mkdir(parents=True,exist_ok=True);(GEN/'vehicle_combat_data.h').write_text('\n'.join(lines)+'\n')
    print(json.dumps(values,indent=2))

if __name__=='__main__':main()
