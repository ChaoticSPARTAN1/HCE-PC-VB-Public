"""Exercise the real profile C against SRAM fixtures and presentation-only preset contracts."""
from pathlib import Path
import datetime
import hashlib
import json
import os
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build/tests/quality-presets'
HARNESS=r'''
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
volatile unsigned char profile_test_sram[32768];
#define SRAM profile_test_sram
#include "profile.c"
#define CHECK(x) do { cases++; if (!(x)) { fprintf(stderr,"line%d: %s\n",__LINE__,#x); exit(1); } } while(0)
static int cases;
static const unsigned char expected[6][5]={
 {4,2,0,0,0},{4,2,0,1,0},{4,2,1,1,1},{2,1,1,2,1},{1,1,1,2,2},{0,0,1,2,2}};
static void fields(int v,int r,int g,int f,int d) {
 profile.vehicle_detail=v;profile.view_scale=r;profile.ground_detail=g;profile.effects_quality=f;profile.decal_quality=d;
}
static void gameplay_unchanged(PlayerProfile before) {
 CHECK(!memcmp(&before,&profile,offsetof(PlayerProfile,vehicle_detail)));
 CHECK(before.sandbox_radial==profile.sandbox_radial);
}
int main(void) {
 PlayerProfile defaults=profile;
 CHECK(profile_quality_current()==QUALITY_MEDIUM);
 CHECK(VEH_DETAIL_CINEMATIC==0 && VEH_DETAIL_HIGH==1 && VEH_DETAIL_MEDIUM==2 && VEH_DETAIL_LOW==3 && VEH_DETAIL_SUPER_LOW==4);
 CHECK(offsetof(PlayerProfile,effects_quality)>offsetof(PlayerProfile,sandbox_radial));
 for(int p=0;p<6;p++) {
  profile=defaults;profile.armor=17;strcpy(profile.name,"TEST 0123");profile.layout=LAYOUT_CLASSIC;
  profile.sandbox_radial=1;profile.pistol_auto=0;profile.suicide_penalty=0;profile.ladders=LADDERS_CLASSIC;
  PlayerProfile before=profile;
  CHECK(profile_quality_apply(p));gameplay_unchanged(before);
  const unsigned char *e=expected[p];
  CHECK(profile.vehicle_detail==e[0] && profile.view_scale==e[1] && profile.ground_detail==e[2] && profile.effects_quality==e[3] && profile.decal_quality==e[4]);
  CHECK(profile_quality_current()==p);
  PlayerProfile saved=profile;memset((void*)profile_test_sram,0xa5,sizeof(profile_test_sram));profile_save();
  CHECK(profile_test_sram[P2+29]==e[0]+1 && profile_test_sram[P2+31]==e[1]+1);
  CHECK(profile_test_sram[P2+33]=='Q' && profile_test_sram[P2+34]==1);
  for(int i=0;i<P2;i++) CHECK(profile_test_sram[i]==0xa5);
  for(int i=P2+37;i<(int)sizeof(profile_test_sram);i++) CHECK(profile_test_sram[i]==0xa5);
  profile=defaults;profile_load();CHECK(!memcmp(&saved,&profile,sizeof(profile)));
 }
 for(int v=0;v<5;v++) for(int r=0;r<3;r++) for(int g=0;g<2;g++) for(int f=0;f<3;f++) for(int d=0;d<3;d++) {
  fields(v,r,g,f,d);PlayerProfile before=profile;int want=QUALITY_CUSTOM;
  for(int i=0;i<6;i++)if(v==expected[i][0] && r==expected[i][1] && g==expected[i][2] && f==expected[i][3] && d==expected[i][4])want=i;
  CHECK(profile_quality_current()==want);CHECK(!memcmp(&before,&profile,sizeof(profile)));
 }
 PlayerProfile custom=profile;
 CHECK(!profile_quality_apply(QUALITY_CUSTOM));CHECK(!profile_quality_apply(-1));CHECK(!profile_quality_apply(255));
 CHECK(!memcmp(&custom,&profile,sizeof(profile)));
 for(int blank=0;blank<2;blank++)for(int v=0;v<4;v++)for(int r=0;r<3;r++)for(int g=0;g<2;g++) {
  profile=defaults;fields(v,r,g,0,0);profile_save();
  memset((void*)(profile_test_sram+P2+33),blank ? 255:0,4);
  profile=defaults;profile_load();
  CHECK(profile.vehicle_detail==v && profile.view_scale==r && profile.ground_detail==g);
  CHECK(profile.effects_quality==PRESENT_FULL && profile.decal_quality==PRESENT_FULL);
 }
 profile=defaults;profile_save();profile_test_sram[P2+29]=6;profile_test_sram[P2+31]=255;
 profile_test_sram[P2+35]=255;profile_test_sram[P2+36]=3;profile_load();
 CHECK(profile.vehicle_detail==VEH_DETAIL_CINEMATIC && profile.view_scale==1);
 CHECK(profile.effects_quality==PRESENT_FULL && profile.decal_quality==PRESENT_FULL);
 profile=defaults;memset((void*)profile_test_sram,0,sizeof(profile_test_sram));
 memcpy((void*)profile_test_sram,"HCE1",4);profile_test_sram[4]=7;memcpy((void*)(profile_test_sram+5),"OLD PLAYER",11);
 profile_load();CHECK(profile.armor==7 && !strcmp(profile.name,"OLD PLAYER"));
 CHECK(profile_quality_current()==QUALITY_MEDIUM && profile_test_sram[0]==0 && profile_test_sram[P2+33]=='Q');
 printf("{\"ok\":true,\"assertions\":%d,\"combinations\":270,\"legacy_fixtures\":48,\"preset_roundtrips\":6,\"profile_bytes\":%u}\n",cases,(unsigned)sizeof(profile));
 return 0;
}
'''

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    harness=OUT/'profile_contract.c'
    harness.write_text('#include <stddef.h>\n'+HARNESS)
    env=dict(os.environ)
    if os.name=='nt' and Path(r'C:\msys64\usr\bin').is_dir():
        env['PATH']=r'C:\msys64\usr\bin;'+env.get('PATH','')
    compiler=env.get('CC') or shutil.which('gcc',path=env.get('PATH'))
    if not compiler:raise RuntimeError('Install GCC or set CC to a host C compiler executable')
    binary=OUT/('profile_contract.exe' if os.name=='nt' else 'profile_contract')
    command=[compiler,'-O2','-std=c11','-Wno-pointer-to-int-cast',
             '-I'+str(ROOT/'src'),str(harness),'-o',str(binary)]
    result=subprocess.run(command,env=env,capture_output=True,text=True)
    (OUT/'compile.log').write_text(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError(result.stderr)
    run=subprocess.run([str(binary)],env=env,capture_output=True,text=True)
    if run.returncode:raise RuntimeError(run.stdout+run.stderr)
    proof=json.loads(run.stdout)
    proof.update(timestamp_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                 source_sha256={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ('src/profile.c','src/engine.h')},
                 scope='Host actual profile.c and engine.h; physical/native menu input and frame timing remain separate')
    (OUT/'host-profile-proof.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps(proof,indent=2))

if __name__=='__main__':main()
