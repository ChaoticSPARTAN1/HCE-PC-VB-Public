"""Drive the ROM in mgba-sdl through its GDB stub: inject keys, read memory,
rebuild screenshots (Mode 4 BG2 + 4bpp OBJ) and sample the profiler.

    python tools/mgba_harness.py smoke        # menu -> match -> autoplay benchmark
    python tools/mgba_harness.py bench 30     # autoplay benchmark for N seconds
    python tools/mgba_harness.py flickercheck 40  # real window captures of consecutive frames (start, autoplay, firing); flags outliers
    python tools/mgba_harness.py lobby        # System Link lobby screens (no cable: NOT CONNECTED)
    python tools/mgba_harness.py loopback 40  # 2-human lockstep vs the in-ROM loopback peer (lossy link)
    python tools/mgba_harness.py determinism  # record matches, replay each twice, compare hash sequences
    python tools/mgba_harness.py determinism 900 --selftest   # must catch an injected divergence
    python tools/mgba_harness.py poses        # fixed-pose render benchmark (route-independent A/B)
    python tools/mgba_harness.py layouttest   # HALO and CLASSIC button layouts: every action scripted, Controls page shots
    python tools/mgba_harness.py streakcost   # streak draw cycles per frame with many streaks on screen
    python tools/mgba_harness.py fxshots      # streaks, tracers, muzzle flashes, creek water screenshots (fx-*.png)
    python tools/mgba_harness.py showcase     # new weapons, pickups, soldiers at distance, scenery screenshots
    python tools/mgba_harness.py walltest 120 # bot autoplay; fails if any damage passed through a wall (or a fall death)
    python tools/mgba_harness.py falltest 180 # creek bank walks and jumps, then autoplay; fall deaths with history
    python tools/mgba_harness.py powertest    # active camo + overshield (CE): reveal/fade, bot perception, viewmodel blend, HUD layers
    python tools/mgba_harness.py weapontest   # tag weapon tuning: pistol rate cap, AR bloom, plasma multipliers, melee, needler homing + supercombine
    python tools/mgba_harness.py loadouttest [maps]  # every starting weapon spawns in hand and fires, on every map
    python tools/mgba_harness.py decaltest    # impact decals + debris: wall/floor holes, plasma hot/cool, scorch, creek splash, cost A/B
    python tools/mgba_harness.py sensors      # tilt/gyro/rumble detection: plain SRAM cart, then the mGBA sensor override
    python tools/mgba_harness.py motion       # synthetic tilt/gyro -> turn/pitch, pitch views, pause CONTROLS, aim slowdown
    python tools/mgba_harness.py bench 30 --level   # bench with the player's view kept level (A/B against older ROMs)
    python tools/mgba_harness.py ammotest     # sourced loaded/reserve rounds and MP grenades on spawn and respawn, CE pickup top-up
    python tools/mgba_harness.py jumptest     # CE jump: the Wizard ring -> centre second floor, Battle Creek and Prisoner jump links
    python tools/mgba_harness.py teleporttest [maps]  # entrance -> paired exit; blocked exit: telefrag after 90 ticks
    python tools/mgba_harness.py laddertest [maps]    # ladder LIFT and CLASSIC to the landing
    python tools/mgba_harness.py reachtest [maps]     # per-map placement reachability; a bot fetches the hard ones
    python tools/mgba_harness.py creditstest  # main menu CREDITS: first page, scroll to the end, back
"""
import json
import atexit
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
import os
# HCE_ROM_DIR: run another build (e.g. a saved baseline) with the same harness.
_RD = Path(os.environ['HCE_ROM_DIR']) if os.environ.get('HCE_ROM_DIR') else ROOT / 'build'
GEN = Path(os.environ.get('HCE_GEN_DIR', ROOT / 'build' / 'gen'))
ROM = _RD / 'halo-ce-gba-quick-battle.gba'
ELF = _RD / 'halo-ce-gba-quick-battle.elf'
MGBA = ROOT / 'tools-local' / 'mgba' / 'mGBA-0.10.5-win64' / 'mGBA.exe'   # the SDL build has no working GDB stub
NM = Path(r'C:\msys64\opt\devkitpro\devkitARM\bin\arm-none-eabi-nm.exe')
SHOTS = Path(os.environ['HCE_SHOTS']) if os.environ.get('HCE_SHOTS') else ROOT / 'build' / 'shots'

KEYS = dict(A=1, B=2, SELECT=4, START=8, RIGHT=16, LEFT=32, UP=64, DOWN=128, R=256, L=512)


def symbols():
    out = subprocess.run([str(NM), str(ELF)], capture_output=True, text=True).stdout
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


class Gdb:
    def __init__(self, port=2345):
        for _ in range(50):
            try:
                self.s = socket.create_connection(('127.0.0.1', port), timeout=5)
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError('could not connect to mGBA GDB stub')
        self.s.settimeout(10)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.buf = b''
        self.running = False

    def _read_packet(self):
        while True:
            while b'$' not in self.buf:
                self.buf += self.s.recv(65536)
            start = self.buf.index(b'$')
            while b'#' not in self.buf[start:] or len(self.buf) < self.buf.index(b'#', start) + 3:
                self.buf += self.s.recv(65536)
            end = self.buf.index(b'#', start)
            data = self.buf[start + 1:end]
            self.buf = self.buf[end + 3:]
            self.s.sendall(b'+')
            return data

    def cmd(self, data):
        pkt = b'$' + data + b'#' + ('%02x' % (sum(data) & 0xFF)).encode()
        self.s.sendall(pkt)
        return self._read_packet()

    def cont(self):
        pkt = b'$c#63'
        self.s.sendall(pkt)
        self.running = True

    def pause(self):
        if not self.running:
            return
        self.s.sendall(b'\x03')
        self._read_packet()
        self.running = False

    def read(self, addr, n):
        out = b''
        while n > 0:
            k = min(n, 512)
            r = self.cmd(b'm%x,%x' % (addr, k))
            if len(r) != k * 2:
                raise RuntimeError('read %x,%x failed: %r' % (addr, k, r[:40]))
            out += bytes.fromhex(r.decode())
            addr += k; n -= k
        return out

    def write(self, addr, data):
        for offset in range(0,len(data),512):
            block=data[offset:offset+512]
            r=self.cmd(b'M%x,%x:'%(addr+offset,len(block))+block.hex().encode())
            if r!=b'OK':raise RuntimeError('write failed: %r'%r)


SIZES = {(0, 0): (8, 8), (0, 1): (16, 16), (0, 2): (32, 32), (0, 3): (64, 64),
         (1, 0): (16, 8), (1, 1): (32, 8), (1, 2): (32, 16), (1, 3): (64, 32),
         (2, 0): (8, 16), (2, 1): (8, 32), (2, 2): (16, 32), (2, 3): (32, 64)}


def bgr(c):
    return ((c & 31) << 3, ((c >> 5) & 31) << 3, ((c >> 10) & 31) << 3)


def compose(io, vram, pal, oam, by=0, pd=None, pa=0x100):
    dispcnt = struct.unpack_from('<H', io, 0)[0]
    bg2cnt = struct.unpack_from('<H', io, 0xC)[0]
    # BG2 affine registers are write-only. The match view (sprites on) doubles
    # rows; menus (sprites off) are 1:1.
    if pd is None:                       # older ROMs: guess from the sprite layer
        pd = 0x80 if dispcnt & 0x1000 else 0x100
    pb, pc = 0, 0
    bx = 0
    if not dispcnt & 0x1000:
        by = 0
    bgpal = [bgr(c) for c in struct.unpack_from('<256H', pal, 0)]
    objpal = [bgr(c) for c in struct.unpack_from('<256H', pal, 512)]
    img = Image.new('RGB', (240, 160), bgpal[0])
    px = img.load()
    if dispcnt & 0x80:
        return Image.new('RGB', (240, 160), (255, 255, 255))
    base = 0xA000 if dispcnt & 0x10 else 0
    if (dispcnt & 7) == 4 and dispcnt & 0x400:
        for y in range(160):
            for x in range(240):
                tx = (pa * x + pb * y + bx) >> 8
                ty = (pc * x + pd * y + by) >> 8
                if 0 <= tx < 240 and 0 <= ty < 160:
                    i = vram[base + ty * 240 + tx]
                    if i:
                        px[x, y] = bgpal[i]
    if dispcnt & 0x1000:
        bgprio = bg2cnt & 3
        entries = []
        for i in range(128):
            a0, a1, a2 = struct.unpack_from('<3H', oam, i * 8)
            if (a0 >> 8) & 3 == 2 or (a0 >> 8) & 1:
                continue
            prio = (a2 >> 10) & 3
            entries.append((prio, i, a0, a1, a2))
        entries.sort(key=lambda e: (-e[0], -e[1]))
        for prio, i, a0, a1, a2 in entries:
            w, h = SIZES.get((a0 >> 14, a1 >> 14), (8, 8))
            ox = a1 & 0x1FF; oy = a0 & 0xFF
            if ox >= 240: ox -= 512
            if oy >= 160: oy -= 256
            tile = a2 & 0x3FF; bank = a2 >> 12
            hflip = a1 & 0x1000; vflip = a1 & 0x2000
            tw = w // 8
            for yy in range(h):
                for xx in range(w):
                    sx = ox + xx; sy = oy + yy
                    if not (0 <= sx < 240 and 0 <= sy < 160):
                        continue
                    lx = w - 1 - xx if hflip else xx
                    ly = h - 1 - yy if vflip else yy
                    t = tile + (ly // 8) * tw + lx // 8
                    off = 0x10000 + t * 32 + (ly % 8) * 4 + (lx % 8) // 2
                    v = vram[off]
                    c = (v >> 4) if lx & 1 else (v & 15)
                    if c and (prio <= bgprio or True):
                        px[sx, sy] = objpal[bank * 16 + c]
    return img


REAL_SHOT_PS = r"""
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public class HcWin { [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
 [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint f);
 public struct RECT { public int L, T, R, B; } }
'@
$h = (Get-Process -Id %d).MainWindowHandle
$r = New-Object HcWin+RECT
[HcWin]::GetWindowRect($h, [ref]$r) | Out-Null
$bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$dc = $g.GetHdc(); [HcWin]::PrintWindow($h, $dc, 2) | Out-Null; $g.ReleaseHdc($dc)
$bmp.Save('%s')
"""


def gdb_port_free(port=2345):
    """True when no other mGBA GDB stub holds the port. Two harness sessions at
    once would both talk to whichever emulator owns it (garbage readings,
    aborted connections, and a window being paused and resumed by two clients)."""
    t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        t.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False
    finally:
        t.close()


class Session:
    def __init__(self, visible=True):
        SHOTS.mkdir(parents=True, exist_ok=True)
        if not gdb_port_free():
            raise SystemExit('mgba_harness: GDB port 2345 is in use (another harness or mGBA -g is running); not starting')
        self.sym = symbols()
        args = [str(MGBA), '-g', str(ROM)]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # A setup assertion may happen before the caller receives this Session.
        # Keep that failed fixture from leaving its emulator on the GDB port.
        atexit.register(self.close)
        time.sleep(1.0)
        try:
            self.g = Gdb()
            self.g.cmd(b'?')
        except Exception:
            self.close()
            raise

    def run(self, seconds):
        self.g.cont(); time.sleep(seconds); self.g.pause()

    def keys(self, names):
        mask = 0x8000
        for n in names:
            mask |= KEYS[n]
        self.g.write(self.sym['dbg_keys'], struct.pack('<H', mask))

    def tap(self, name, hold=0.25, after=0.4):
        self.keys([name]); self.run(hold); self.keys([]); self.run(after)

    def hold(self, names, seconds):
        self.keys(names); self.run(seconds); self.keys([])

    def autoplay(self, on):
        self.g.write(self.sym['dbg_autoplay'], struct.pack('<H', 1 if on else 0))

    def shot(self, name, objs=True):
        io = self.g.read(0x04000000, 0x60)
        pal = self.g.read(0x05000000, 1024)
        vram = self.g.read(0x06000000, 0x18000)
        oam = self.g.read(0x07000000, 1024) if objs else struct.pack('<H', 0x0200) * 512   # objs=False: world layer only
        by = 0
        if 'buf_disp' in self.sym:       # triple-buffered match view: buffer 2 is rows 80..159
            by = (80 << 8) if self.g.read(self.sym['buf_disp'], 1)[0] == 2 else 0
        pd = None
        if 'dbg_bg2pd' in self.sym:      # the game mirrors the write-only BG2PD here
            pd = struct.unpack('<H', self.g.read(self.sym['dbg_bg2pd'], 2))[0]
            if pd >= 0x100: by = 0
        pa=self.u16('dbg_bg2pa') if 'dbg_bg2pa' in self.sym else 0x100
        img = compose(io, vram, pal, oam, by, pd, pa)
        path = SHOTS / (name + '.png')
        img.resize((480, 320), Image.NEAREST).save(path)
        return path

    def real_shot(self, name):
        """Capture the mGBA window itself (Windows PrintWindow). The composed
        shot() rebuilds the frame from VRAM and the dbg_bg2pd mirror, so it
        cannot show a wrong write-only display register; this can."""
        path = SHOTS / (name + '-real.png')
        self.g.cont(); time.sleep(0.4)
        try:
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', REAL_SHOT_PS % (self.proc.pid, str(path))],
                           capture_output=True, timeout=30)
        finally:
            self.g.pause()
        return path

    def profile(self):
        keys = ['frame', 'clear', 'transform', 'raster', 'sim', 'fps_x10', 'tris_drawn', 'worst_frame',
                'ticks', 'rays', 'ray_cyc', 'bots', 'move', 'proj', 'pixels', 'binned',
                'avg_frame', 'avg_sim', 'avg_xform', 'avg_raster', 'avg_tris', 'avg_bb']
        if 'render_streak' in self.sym:      # streak builds: draw cycles and pieces per frame
            keys += ['avg_stk', 'avg_nstk']
        keys += ['wf_sim', 'wf_xform', 'wf_raster', 'wf_ticks', 'link_isr', 'net']
        raw = self.g.read(self.sym['prof'], 4 * len(keys))
        return dict(zip(keys, struct.unpack('<%dI' % len(keys), raw)))

    def u16(self, name, value=None):
        if value is not None:
            self.g.write(self.sym[name], struct.pack('<H', value))
        return struct.unpack('<H', self.g.read(self.sym[name], 2))[0]

    def u32s(self, name, n, offset=0):
        return list(struct.unpack('<%dI' % n, self.g.read(self.sym[name] + offset, 4 * n)))

    def close(self):
        g = getattr(self, 'g', None)
        if g is not None:
            try:
                g.s.close()
            except OSError:
                pass
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=5)
        atexit.unregister(self.close)


def bench(s, seconds, tag):
    samples = []
    t = 0
    while t < seconds:
        s.run(2.0); t += 2
        p = s.profile()
        samples.append(p)
        if len(samples) % 3 == 0:
            s.shot('%s-%02d' % (tag, len(samples)))
    fps = [p['fps_x10'] / 10 for p in samples if p['fps_x10']]
    worst = max(p['worst_frame'] for p in samples)
    wsample = max(samples, key=lambda p: p['worst_frame'])
    return dict(samples=len(samples), fps_min=min(fps) if fps else 0, fps_avg=sum(fps) / len(fps) if fps else 0,
                fps_max=max(fps) if fps else 0, worst_frame_cycles=worst, worst_frame_fps=round(16777216 / worst, 2) if worst else 0,
                last=samples[-1] if samples else None,
                worst_breakdown={k: wsample[k] for k in ('worst_frame', 'wf_sim', 'wf_xform', 'wf_raster', 'wf_ticks')} if samples else None,
                avg={k: round(sum(p[k] for p in samples) / len(samples)) for k in samples[0]} if samples else None)


def smoke():
    s = Session()
    try:
        s.run(2.5); s.shot('01-title')
        s.tap('START', after=0.6); s.shot('02-main-menu')
        set_layout(s, 'HALO')                  # the default layout
        s.tap('A', after=0.6); pick_map(s); s.run(0.2)
        s.shot('03-quick-battle'); s.real_shot('03-quick-battle')
        s.tap('RIGHT'); s.tap('RIGHT'); s.shot('04-quick-battle-heroic')
        press_start(s); s.shot('05-spawn')
        s.hold(['UP'], 1.5); s.shot('06-walk')
        s.hold(['RIGHT'], 0.6); s.shot('07-turn')
        s.hold([fire_key(s)], 1.0); s.shot('08-fire')
        open_pause(s); s.shot('09-pause'); s.tap('START', after=0.3)
        s.autoplay(True)
        result = bench(s, 30, '10-auto')
        s.shot('11-auto-end')
        # Back to the menus (pause -> QUIT) and into the setup screen again:
        # menus must come back at 1:1 with no match page/row state left over.
        s.autoplay(False)
        quit_match(s)
        s.shot('12-main-after-match'); s.real_shot('12-main-after-match')
        s.tap('A', after=0.8); s.shot('13-setup-after-match'); s.real_shot('13-setup-after-match')
        print(json.dumps(result, indent=2))
        (SHOTS / 'bench.json').write_text(json.dumps(result, indent=2))
    finally:
        s.close()


def bench_only(seconds, level=False):
    s = Session()
    try:
        s.run(2.5); s.tap('START', after=0.6)
        if level and 'dbg_level_view' in s.sym:
            s.u16('dbg_level_view', 1)        # A/B against older ROMs: keep the bench player's view level
        s.tap('A', after=0.6); pick_map(s); s.tap('START', after=2.5)
        s.autoplay(True)
        result = bench(s, seconds, 'bench')
        print(json.dumps(result, indent=2))
        (SHOTS / 'bench.json').write_text(json.dumps(result, indent=2))
    finally:
        s.close()


def poses():
    """Fixed-pose render benchmark: every spawn and every 4th nav node x 4 yaws, cheapest of 3 frames."""
    s = Session()
    try:
        boot_to_menu(s)
        s.u16('dbg_pose_bench', 1)
        veh = bool(os.environ.get('HCE_POSE_VEH'))   # round 3: the match's (default) vehicles drawn in every pose
        if veh:
            s.u16('dbg_pose_veh', 1)
        start_quick_battle(s)
        c0, d0 = veh_cost(s), s.u32s('dbg_veh_drawn', 1)[0]
        for _ in range(300):              # big maps: 600+ poses
            if s.u16('dbg_pose_bench') == 2:
                break
            s.run(1.0)
        r = s.u32s('pose_result', 8)
        res = dict(total_cycles=r[0], poses=r[1], mean_cycles=round(r[0] / max(1, r[1])), mean_tris=round(r[2] / max(1, r[1]), 1),
                   worst_cycles=r[3], worst_pose=r[4], mean_pixels=round(r[5] / max(1, r[1])),
                   mean_billboard_cycles=round(r[6] / max(1, r[1])), mean_xform_cycles=round(r[7] / max(1, r[1])))
        if veh:
            c1, d1 = veh_cost(s), s.u32s('dbg_veh_drawn', 1)[0]
            n = max(1, d1 - d0)
            res.update(vehicles_drawn=d1 - d0, frames=3 * r[1], veh_xform_bin_per_vehicle=(c1[0] - c0[0]) // n,
                       veh_raster_per_vehicle=(c1[1] - c0[1]) // n, veh_cycles_per_vehicle=(c1[0] - c0[0] + c1[1] - c0[1]) // n,
                       frames_with_vehicles=c1[2] - c0[2])
        print(json.dumps(res, indent=2))
        (SHOTS / 'poses.json').write_text(json.dumps(res, indent=2))
    finally:
        s.close()


def place(s, k, x, y, z, yaw, mode=3):
    """Hold actor k (0 = the player) at x, z (units) facing yaw (binary angle); mode 3 drops from y onto the floor."""
    q = lambda v: int(round(v * 256))
    s.g.write(s.sym['dbg_place'] + k * 10, struct.pack('<5h', q(x), q(y), q(z), yaw if yaw < 32768 else yaw - 65536, mode))


def unplace(s, k):
    s.g.write(s.sym['dbg_place'] + k * 10 + 8, struct.pack('<h', 0))


def yaw_to(cx, cz, tx, tz):
    import math
    return int(round(math.atan2(tx - cx, tz - cz) / (2 * math.pi) * 65536)) & 0xFFFF


def set_loadout(s, a, b, bots=1):
    base = s.sym['setup']
    s.g.write(base, bytes([bots])); s.g.write(base + 4, bytes([a, b]))


def viewmodeltest():
    """All ten weapons: actual OBJ VRAM must match its most recently committed
    ROM frame during idle, firing and melee. Also retain visual review frames."""
    names = ['pistol', 'assault_rifle', 'sniper_rifle', 'rocket_launcher', 'needler',
             'plasma_rifle', 'shotgun', 'plasma_pistol', 'fuel_rod', 'flamethrower']
    s = Session(); results = {}; ok = True
    def sample(label):
        nonlocal ok
        pointer = s.u32s('dbg_vm_last_src', 1)[0]
        size = s.u16('dbg_vm_last_words') * 4
        valid = 0x08000000 <= pointer < 0x0A000000 and 0 < size <= 512 * 32
        equal = valid and s.g.read(pointer, size) == s.g.read(0x06014000, size)
        unsafe, dropped = s.u16('dbg_vm_unsafe_uploads'), s.u16('dbg_oam_dropped')
        good = bool(equal and not unsafe and not dropped)
        results[label] = dict(ok=good, uploaded_bytes=size, unsafe=unsafe, dropped_objects=dropped)
        ok = ok and good
        print(label, results[label], flush=True)
        s.shot('viewmodel-' + label)
    try:
        boot_to_menu(s, 'HALO')
        for weapon, name in enumerate(names):
            if not start_match(s, map_name='beavercreek', loadout=[weapon, (weapon + 1) % 10], bots=0):
                raise RuntimeError('Could not start viewmodel test')
            s.run(0.4); sample(name + '-idle')
            s.keys(['R'])
            for i in range(3):
                s.run(0.15); sample(name + '-fire%d' % i)
            s.keys([]); s.run(2.0)
            tick_tap(s, 'B', 2, after=0.1)
            for i in range(3):
                s.run(0.1); sample(name + '-melee%d' % i)
            leave_match(s)
    finally:
        s.close()
    (SHOTS / 'viewmodeltest.json').write_text(json.dumps(results, indent=2))
    return 0 if ok else 1


def loadingtest():
    """All 19 real loading screens: BIOS VRAM output and palette match ROM."""
    from gba_lz import decompress
    s = Session(); out = {}; ok = True
    try:
        boot_to_menu(s)
        maps = [m['map'] for m in json.loads((GEN/'map_pack.json').read_text())['maps']]
        offsets = s.u32s('loading_map_offsets',len(maps))
        for index,name in enumerate(maps):
            s.tap('A',after=0.5)
            s.g.write(s.sym['setup']+6,bytes([index]));set_loadout(s,1,0,bots=0)
            s.u16('dbg_loading_hold',1)
            for attempt in range(8):
                s.tap('START',hold=0.12,after=0.2)
                if s.u16('dbg_loading_map') == index+1: break
            shown = s.u16('dbg_loading_map') == index+1
            source = s.sym['loading_maps_lz']+offsets[index]
            raw = decompress(s.g.read(source,45000))
            dispcnt = struct.unpack('<H',s.g.read(0x04000000,2))[0]
            page = 0x0600A000 if dispcnt & 16 else 0x06000000
            actual = s.g.read(page,38400)
            equal = actual[24*240:140*240] == raw[24*240:140*240]
            palette = s.g.read(0x05000000,512) == s.g.read(s.sym['loading_map_palettes']+index*512,512)
            good = shown and equal and palette
            out[name] = dict(ok=good,shown=shown,pixels=equal,palette=palette)
            ok &= good
            s.shot('loading-'+name)
            print('loading',name,'OK' if good else 'FAIL',flush=True)
            s.u16('dbg_loading_hold',0);s.run(1.0)
            leave_match(s)
    finally: s.close()
    (SHOTS/'loadingtest.json').write_text(json.dumps(out,indent=2))
    return 0 if ok else 1


def playerarttest():
    """Review source cycles through the real world renderer for all ten weapons."""
    names=['pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','plasma_rifle',
           'shotgun','plasma_pistol','fuel_rod','flamethrower']
    s=Session();out={};ok=True
    try:
        boot_to_menu(s)
        if not start_match(s,map_name='beavercreek',bots=1): return 1
        s.u16('dbg_passive',1)
        cx,cy,cz=15.79,-0.22,14.4
        place(s,0,cx,cy+0.4,cz,49152)
        place(s,1,cx-2.5,cy+0.4,cz,16384)
        s.run(0.8)
        for weapon,name in enumerate(names):
            base=s.sym['act']+ACTOR_SIZE
            s.g.write(base+ACT_OFF['weapon'],bytes([weapon,255]));s.g.write(base+ACT_OFF['cur'],bytes([0]))
            states={}
            review=[('idle',0),('walk',5),('fire',11),('melee',16),('reload',20),('air',22),('death',29),('crouch',30)]
            if 'player_move_anim' in s.sym:
                review += [(state,32+i*4) for i,state in enumerate(('back','left','right','crouch_front','crouch_back','crouch_left','crouch_right'))]
            for state,row in review:
                s.u16('dbg_player_row',row+1)
                for _ in range(20 if 'dbg_player_rows' in s.sym else 1):
                    s.run(0.5)
                    if 'dbg_player_rows' not in s.sym or s.g.read(s.sym['dbg_player_rows']+1,1)[0]==row:break
                s.shot('player-%s-%s'%(name,state))
                states[state]=in_match(s) and ('dbg_player_rows' not in s.sym or s.g.read(s.sym['dbg_player_rows']+1,1)[0]==row)
            out[name]=states;ok &= all(states.values())
        s.u16('dbg_player_row',1)
        s.u16('dbg_showcase',1);s.run(0.5);s.shot('pickups-rerendered')
        st=stack_report(s);ok &= st['region']>=STACK_MIN_REGION and st['free_min']>=STACK_MIN_FREE
        out['stack']=st
        print('playerarttest','OK' if ok else 'FAIL',st,flush=True)
    finally:s.close()
    (SHOTS/'playerarttest.json').write_text(json.dumps(out,indent=2))
    return 0 if ok else 1


def weapon_shots(s, tag, swap_first=False):
    """Idle / fire (and for the plasma pistol: charge, overcharge) of the held weapon."""
    s.run(0.3); s.shot('w-%s-idle' % tag)
    s.keys([fire_key(s)]); s.run(0.1); s.shot('w-%s-fire' % tag); s.run(0.25); s.keys([]); s.run(0.6)


def showcase():
    """Screenshots of the round-3 bake: the four new weapons' viewmodels (idle,
    fire, plasma pistol charge), every pickup kind, soldiers at a few
    distances and the placed scenery (trees, ferns, teleporter field)."""
    s = Session()
    W = dict(shotgun=6, plasma_pistol=7, fuel_rod=8, flamethrower=9)
    try:
        boot_to_menu(s)
        sp = struct.unpack('<4h', s.g.read(s.sym['world_spawns'], 8))
        x0, y0, z0 = sp[0] / 256, sp[1] / 256, sp[2] / 256
        # assault rifle screen (ammo digits + compass) and the plasma rifle heat gauge
        set_loadout(s, 1, 5)
        start_quick_battle(s)
        place(s, 0, x0, y0 + 0.3, z0, sp[3]); place(s, 1, 40, 5, 40, 0, 1)   # bot parked out of sight
        s.run(0.8)
        weapon_shots(s, 'assault_rifle')
        s.keys([fire_key(s)]); s.run(0.8); s.shot('w-assault_rifle-burst'); s.keys([]); s.run(0.3)
        place(s, 0, x0, y0 + 0.3, z0, (sp[3] + 16384) & 0xFFFF); s.run(0.5); s.shot('w-assault_rifle-compass-90')
        s.tap('SELECT', after=0.8)
        s.keys([fire_key(s)]); s.run(1.5); s.shot('w-plasma_rifle-heat'); s.keys([]); s.run(0.3)
        quit_match(s)
        set_loadout(s, W['shotgun'], W['plasma_pistol'])
        start_quick_battle(s)
        place(s, 0, x0, y0 + 0.3, z0, sp[3]); place(s, 1, 40, 5, 40, 0, 1)
        s.run(0.8)
        weapon_shots(s, 'shotgun')
        s.tap('SELECT', after=0.8)
        weapon_shots(s, 'plasma_pistol')
        s.keys([fire_key(s)]); s.run(1.2); s.shot('w-plasma_pistol-charge'); s.real_shot('w-plasma_pistol-charge')
        s.keys([]); s.run(0.08); s.shot('w-plasma_pistol-overcharge'); s.run(1.5)
        quit_match(s)
        set_loadout(s, W['fuel_rod'], W['flamethrower'])
        start_quick_battle(s)
        place(s, 0, x0, y0 + 0.3, z0, sp[3]); place(s, 1, 40, 5, 40, 0, 1)
        s.run(0.8)
        weapon_shots(s, 'fuel_rod')
        s.keys([fire_key(s)]); s.run(0.5); s.shot('w-fuel_rod-projectile'); s.keys([]); s.run(1.0)
        s.tap('SELECT', after=0.8)
        weapon_shots(s, 'flamethrower')
        s.keys([fire_key(s)]); s.run(0.7); s.shot('w-flamethrower-stream'); s.keys([]); s.run(0.5)
        # every pickup kind laid out ahead of the player, in the open creek
        import math
        cx, cy, cz = 15.79, -0.22, 14.4                      # map centre, looking down the creek toward -x
        place(s, 0, cx, cy + 0.4, cz, 49152); place(s, 1, 40, 5, 40, 0, 1)
        s.run(1.0)
        s.u16('dbg_showcase', 1); s.run(0.6); s.shot('pickups')
        # soldiers at distance along the creek (the bot holds a fuel rod / flamethrower)
        for d in (1.5, 3, 6, 10):
            place(s, 1, cx - d, cy + 1.5, cz, 16384)
            s.run(0.8); s.shot('soldier-%02d' % int(d * 10))
        place(s, 1, 40, 5, 40, 0, 1)
        # scenery from nav-node positions (camera x, floor y, z) toward a target (x, z)
        views = [('scenery-pine-near', (13.29, -0.70, 9.4), (15.52, 7.71)), ('scenery-pine-far', (10.79, 0.33, 11.9), (15.52, 7.71)),
                 ('scenery-sapling-near', (18.29, -0.22, 11.9), (20.54, 10.75)), ('scenery-ferns', (15.79, -0.22, 14.4), (16.1, 16.0)),
                 ('scenery-creek-far', (10.79, 0.33, 14.4), (20.0, 14.4)),
                 ('scenery-teleporter', (33.29, -0.22, 14.4), (31.47, 13.8)), ('scenery-teleporter2', (-4.21, -0.22, 14.4), (-3.37, 13.7)),
                 ('scenery-flag-base', (-4.21, -0.22, 11.9), (-0.9, 13.8))]
        for name, (vx, vy, vz), (tx, tz) in views:
            place(s, 0, vx, vy + 0.4, vz, yaw_to(vx, vz, tx, tz))
            s.run(1.2); s.shot(name)
        unplace(s, 0); unplace(s, 1)
    finally:
        s.close()


def fxshots():
    """Oriented streaks, tracers, muzzle flashes and the creek water
    (docs/FX-STREAKS-WATER.md): each weapon pair is fired along the open creek
    with the bot parked downrange as a target, then the bot is released to
    fire back (third-person tracers and muzzle flashes)."""
    s = Session()
    W = dict(pistol=0, ar=1, sniper=2, rocket=3, needler=4, plasma_rifle=5, shotgun=6, plasma_pistol=7, fuel_rod=8, flamethrower=9)
    cx, cy, cz = 15.79, -0.22, 14.4                      # creek centre; -x runs down the creek
    view = 49152

    def setup(a, b):
        set_loadout(s, W[a], W[b])
        start_quick_battle(s)
        place(s, 0, cx, cy + 0.4, cz, view); place(s, 1, cx - 6, cy + 1.5, cz, 16384)
        s.run(1.0)

    def leave():
        unplace(s, 0); unplace(s, 1); s.run(0.2)
        quit_match(s)

    def tap_shots(tag, delays, hold=0.12):
        s.keys([fire_key(s)]); s.run(hold); s.keys([])
        t = hold
        for i, d in enumerate(delays):
            s.run(max(0.02, d - t)); t = d
            s.shot('fx-%s-%d' % (tag, i))
        s.run(0.8)

    def side_shots(tag, n=4, dt=0.08):
        """The bot, held to the left and facing across the view (+z), fires its gun."""
        s.u16('dbg_bot_fire', 1)                   # set first: a held bot is otherwise kept on a 1 s cooldown
        place(s, 1, cx - 5, cy + 1.5, cz - 2.5, 0); s.run(1.3)
        for i in range(n):
            s.run(dt); s.shot('fx-side-%s-%d' % (tag, i))
        s.u16('dbg_bot_fire', 0); s.run(0.3)

    try:
        boot_to_menu(s)
        # input reaches the sim about 0.2 s after the key goes down (mGBA frame pacing + the tick)
        plan = [('rocket', [0.3, 0.45, 0.65]), ('needler', None), ('plasma_rifle', None), ('sniper', [0.22, 0.3, 0.42, 0.65]),
                ('ar', None), ('plasma_pistol', [0.22, 0.32]), ('fuel_rod', [0.3, 0.5]), ('flamethrower', None),
                ('shotgun', [0.2, 0.25, 0.3]), ('pistol', [0.2, 0.25, 0.3])]
        for name, delays in plan:
            setup(name, 'pistol' if name != 'pistol' else 'ar')
            if name == 'sniper':                       # the smoke ribbon lingers ~1.3 s: sample it as it ages
                side_shots(name, 8, 0.2)
            else:
                side_shots(name, 6)
            place(s, 1, cx - 6, cy + 1.5, cz, 16384); s.run(0.8)
            if delays:
                tap_shots(name, delays)
            else:
                s.keys([fire_key(s)]); s.run(0.3); s.shot('fx-%s-0' % name); s.run(0.12); s.shot('fx-%s-1' % name)
                s.run(0.12); s.shot('fx-%s-2' % name); s.keys([]); s.run(0.8)
            if name == 'plasma_pistol':
                s.keys([fire_key(s)]); s.run(1.2); s.keys([]); s.run(0.1); s.shot('fx-overcharge-0'); s.run(0.12); s.shot('fx-overcharge-1'); s.run(1.2)
            leave()
        # creek water from the banks and the bed
        set_loadout(s, W['ar'], W['pistol'])
        start_quick_battle(s)
        place(s, 1, 40, 5, 40, 0, 1)
        # the creek water runs along z (x 12.5..15.9, z 4.7..23.2, surface y -0.61)
        views = [('fx-water-0', (15.79, -0.27, 9.4), (14.0, 18.0)), ('fx-water-1', (13.29, -0.47, 16.9), (14.0, 6.0)),
                 ('fx-water-2', (10.79, 0.33, 14.4), (14.5, 14.4)), ('fx-water-3', (18.29, -0.22, 11.9), (14.0, 12.5))]
        for name, (vx, vy, vz), (tx, tz) in views:
            place(s, 0, vx, vy + 0.4, vz, yaw_to(vx, vz, tx, tz))
            s.run(1.0); s.shot(name); s.run(0.35); s.shot(name + 'b')
        unplace(s, 0); unplace(s, 1)
    finally:
        s.close()


def streakcost():
    """Streak draw cost with streaks on screen: the bot fires across the view
    (dbg_bot_fire) while the player fires down the creek; profile windows are
    sampled after the stream is established. avg_stk = cycles per frame in
    draw_streak, avg_nstk = pieces drawn per frame x100."""
    s = Session()
    W = dict(ar=1, needler=4, plasma_rifle=5, flamethrower=9, rocket=3, sniper=2, pistol=0)
    cx, cy, cz = 15.79, -0.22, 14.4
    out = {}
    try:
        boot_to_menu(s)
        for name in ('ar', 'needler', 'plasma_rifle', 'flamethrower', 'rocket', 'sniper'):
            set_loadout(s, W[name], W['pistol'] if name != 'pistol' else W['ar'])
            start_quick_battle(s)
            place(s, 0, cx, cy + 0.4, cz, 49152)
            s.u16('dbg_bot_fire', 1); place(s, 1, cx - 5, cy + 1.5, cz - 2.5, 0)
            s.keys([fire_key(s)]); s.run(2.2)
            rows = []
            for i in range(3):
                s.run(1.1); rows.append(s.profile())
            s.keys([]); s.u16('dbg_bot_fire', 0)
            out[name] = {k: round(sum(r[k] for r in rows) / len(rows)) for k in ('avg_stk', 'avg_nstk', 'avg_frame', 'avg_raster', 'avg_bb', 'fps_x10')}
            out[name]['stk_pct'] = round(100.0 * out[name]['avg_stk'] / max(1, out[name]['avg_frame']), 2)
            out[name]['cyc_per_piece'] = round(out[name]['avg_stk'] * 100 / max(1, out[name]['avg_nstk']))
            unplace(s, 0); unplace(s, 1); s.run(0.2)
            quit_match(s)
        print(json.dumps(out, indent=2))
        (SHOTS / 'streakcost.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()


ACTOR_SIZE = 180       # sizeof(Actor), game.c (bot paths in bot_path[]; powertest checks it against dbg_actor_off)
ACT_OFF = dict(x=0, y=4, z=8, yaw=24, shield=28, health=30, weapon=40, mag=42, cur=50, frags=51)


def actor(s, k):
    raw = s.g.read(s.sym['act'] + k * ACTOR_SIZE, 56)
    x, y, z = struct.unpack('<3i', raw[0:12])
    yaw, = struct.unpack('<H', raw[24:26])
    shield, health = struct.unpack('<2h', raw[28:32])
    mag = struct.unpack('<2h', raw[42:46])
    cur, frags = raw[50], raw[51]
    return dict(x=x / 4096, y=y / 4096, z=z / 4096, yaw=yaw, shield=shield, health=health, mag=mag[cur], cur=cur, frags=frags)


def layouttest():
    """Button layouts: scripted presses for every action in HALO and CLASSIC
    (fire, grenade, melee on a held bot, jump, strafe, turn, swap, radial,
    and HALO's START tap / hold / START+SELECT), plus the Controls page and
    button guide screenshots. Fails (exit 1) when an action does not happen."""
    s = Session()
    cx, cy, cz = 15.79, -0.22, 14.4
    out, ok = {}, True

    def u8(name):
        return s.g.read(s.sym[name], 1)[0]

    def check(tag, cond, info):
        nonlocal ok
        out[tag] = dict(ok=bool(cond), **info)
        ok = ok and bool(cond)
        print('%-28s %s %s' % (tag, 'OK ' if cond else 'FAIL', info))

    def seq():
        return s.g.read(s.sym['avis'] + 3, 1)[0]     # ActorVis.seq of actor 0: one per shot

    def fresh(layout):
        set_loadout(s, 1, 0)                         # AR + pistol, one bot
        set_layout(s, layout)
        start_quick_battle(s)
        place(s, 0, cx, cy + 0.4, cz, 49152); place(s, 1, cx - 0.45, cy + 1.5, cz, 16384, 3)
        s.run(1.0)
        # Wait for the fixture to finish its drop. Under host load a wall-clock
        # second left the bot airborne >0.47 units above the player, outside the
        # game's melee height test; shooting was then the correct behavior.
        fields=act_off(s);ground_offset=fields['alive']+2  # consecutive u8 alive/is_bot/on_ground
        for _ in range(80):
            grounded=[s.g.read(s.sym['act']+k*fields['size']+ground_offset,1)[0] for k in (0,1)]
            if all(grounded):break
            s.run(0.1)
        if not all(grounded):raise RuntimeError('Layout melee fixture did not land: '+str([actor(s,k) for k in (0,1)]))

    try:
        boot_to_menu(s, 'HALO')
        for L in ('HALO', 'CLASSIC'):
            p = L.lower()
            fresh(L)
            F = fire_key(s)
            # fire at a held bot point-blank: HALO shoots (no smart melee), CLASSIC melees
            b0, q0 = actor(s, 1), seq()
            s.tap(F, hold=0.12, after=0.3)
            b1, q1 = actor(s, 1), seq()
            hurt = (b0['shield'] + b0['health']) - (b1['shield'] + b1['health'])
            if L == 'HALO':
                check(p + '-fire-pointblank', q1 > q0, dict(shots=q1 - q0, damage=hurt))
            else:
                check(p + '-fire-smart-melee', q1 == q0 and hurt >= 60, dict(shots=q1 - q0, damage=hurt))
            s.run(2.0)
            # melee: HALO B
            if L == 'HALO':
                b0, q0 = actor(s, 1), seq()
                s.tap('B', hold=0.12, after=0.3)
                b1 = actor(s, 1)
                hurt = (b0['shield'] + b0['health']) - (b1['shield'] + b1['health'])
                check(p + '-melee-B', hurt >= 60 and seq() == q0, dict(damage=hurt))
            # hold fire: automatic AR keeps firing (bot moved off: CLASSIC would melee it point-blank)
            place(s, 1, cx - 5, cy + 1.5, cz, 16384, 3); s.run(0.6)
            q0 = seq(); s.hold([F], 0.6); s.run(0.2)
            check(p + '-fire-held', seq() - q0 >= 5, dict(shots=(seq() - q0) & 255))
            s.shot('lay-%s-fire' % p)
            # grenade
            f0 = actor(s, 0)['frags']
            if L == 'HALO':
                s.tap('L', hold=0.12, after=0.5)
            else:
                s.keys(['L', 'R']); s.run(0.12); s.keys([]); s.run(0.5)
            check(p + '-grenade', actor(s, 0)['frags'] == f0 - 1, dict(frags=[f0, actor(s, 0)['frags']]))
            s.run(2.5)
            # free movement from here
            place(s, 1, 40, 5, 40, 0, 1); unplace(s, 0); s.run(0.6)
            # jump
            a0 = actor(s, 0); peak = a0['y']
            s.keys(['A' if L == 'HALO' else 'B']); s.run(0.15); s.keys([])   # (runs under ~0.1 s may not reach a tick)
            for _ in range(6):
                s.run(0.1); peak = max(peak, actor(s, 0)['y'])
            check(p + '-jump', peak - a0['y'] > 0.15, dict(rise=round(peak - a0['y'], 3)))
            s.run(0.8)
            # turn (D-pad right alone)
            a0 = actor(s, 0)
            s.hold(['RIGHT'], 0.4); s.run(0.1)
            a1 = actor(s, 0)
            check(p + '-turn', a1['yaw'] != a0['yaw'], dict(yaw=[a0['yaw'], a1['yaw']]))
            # strafe right: HALO A held + RIGHT (after the jump lands), CLASSIC R
            s.run(0.5)
            a0 = actor(s, 0)
            if L == 'HALO':                  # A jumps on its press: with the CE jump (39 ticks of air, weak air control) wait for the landing
                s.keys(['A']); s.run(1.6); s.keys(['A', 'RIGHT']); s.run(0.7); s.keys([])
            else:
                s.hold(['R'], 0.7)
            s.run(0.1)
            a1 = actor(s, 0)
            import math
            yaw = a0['yaw'] / 65536 * 2 * math.pi
            rx, rz = math.cos(yaw), -math.sin(yaw)          # camera right in world x/z
            side = (a1['x'] - a0['x']) * rx + (a1['z'] - a0['z']) * rz
            check(p + '-strafe-right', side > 0.3 and a1['yaw'] == a0['yaw'], dict(side=round(side, 2), yaw=[a0['yaw'], a1['yaw']]))
            # swap: SELECT taps of 1 (between two ticks), 2, 4 and 6 ticks each switch weapons
            for n in (0, 1, 2, 4, 6):                    # 0: pressed and released between two ticks
                c0 = actor(s, 0)['cur']
                tick_tap(s, 'SELECT', n, after=0.6)
                check('%s-select-tap-swap-%dt' % (p, n), actor(s, 0)['cur'] != c0, dict(cur=[c0, actor(s, 0)['cur']]))
            # radial: SELECT hold
            s.keys(['SELECT']); s.run(0.5)
            check(p + '-select-hold-radial', s.u16('radial_open') != 0 if False else s.g.read(s.sym['radial_open'], 1)[0] == 1, {})
            s.shot('lay-%s-radial' % p)
            s.keys([]); s.run(0.5)
            if L == 'HALO':
                # START tap: reload (fire a few rounds first)
                if actor(s, 0)['cur'] != 0: tick_tap(s, 'SELECT', 3, after=0.8)   # back to the AR
                s.hold(['R'], 0.4); s.run(0.3)
                m0 = actor(s, 0)['mag']
                # Edge-only tap: three input/render frames can span a scoreboard
                # hold on slow maps. Hold behavior is checked separately below.
                tick_tap(s, 'START', 0, after=4.2)   # AR reload: 102 ticks (tag)
                m1 = actor(s, 0)['mag']
                check(p + '-start-tap-reload', m1 > m0 and u8('paused') == 0, dict(mag=[m0, m1], paused=u8('paused')))
                # START hold: scoreboard peek, no reload, no pause
                s.keys(['START']); s.run(0.7)
                peek = u8('score_peek')
                s.shot('lay-halo-start-hold-score')
                s.keys([]); s.run(0.4)
                check(p + '-start-hold-score', peek == 1 and u8('paused') == 0, dict(score_peek=peek))
                # START + SELECT: pause, never swap / reload / radial
                c0, m0 = actor(s, 0)['cur'], actor(s, 0)['mag']
                s.keys(['START']); s.run(0.08); s.keys(['START', 'SELECT']); s.run(0.15)
                paused = u8('paused'); s.shot('lay-halo-pause-combo')
                s.keys([]); s.run(0.4)
                s.tap('START', after=0.6)                     # resume
                a = actor(s, 0)
                check(p + '-start-select-pause', paused == 1 and a['cur'] == c0 and a['mag'] == m0 and u8('paused') == 0
                      and s.g.read(s.sym['radial_open'], 1)[0] == 0,
                      dict(paused=paused, cur=[c0, a['cur']], mag=[m0, a['mag']]))
                # same, SELECT first
                c0 = actor(s, 0)['cur']
                s.keys(['SELECT']); s.run(0.08); s.keys(['SELECT', 'START']); s.run(0.15)
                paused = u8('paused'); s.keys([]); s.run(0.4); s.tap('START', after=0.6)
                check(p + '-select-start-pause', paused == 1 and actor(s, 0)['cur'] == c0, dict(paused=paused, cur=[c0, actor(s, 0)['cur']]))
            # Controls page and guide from the pause menu (solo: RESUME, RESTART, CONTROLS, QUIT)
            open_pause(s); s.tap('DOWN'); s.tap('DOWN'); s.tap('A', after=0.6)
            s.shot('lay-%s-controls' % p)
            s.tap('R', after=0.4); s.shot('lay-%s-guide' % p); s.tap('B', after=0.3); s.tap('B', after=0.4)
            s.tap('DOWN'); s.tap('A', after=1.0)             # back in the pause menu on CONTROLS: QUIT is next
        print('layouttest', 'OK' if ok else 'FAILED')
        (SHOTS / 'layouttest.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


CAPTURE_PS = r"""
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public class HcCap { [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
 [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint f);
 public struct RECT { public int L, T, R, B; } }
'@
$h = (Get-Process -Id %d).MainWindowHandle
while ($true) {
  $path = [Console]::In.ReadLine(); if ($path -eq $null -or $path -eq '') { break }
  $r = New-Object HcCap+RECT; [HcCap]::GetWindowRect($h, [ref]$r) | Out-Null
  $bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $dc = $g.GetHdc(); [HcCap]::PrintWindow($h, $dc, 2) | Out-Null; $g.ReleaseHdc($dc)
  $bmp.Save($path); $g.Dispose(); $bmp.Dispose()
  [Console]::Out.WriteLine('ok'); [Console]::Out.Flush()
}
"""


def flickercheck(frames=40):
    """Real mGBA window captures of consecutive presented frames (a breakpoint on
    video_flip: one stop per rendered frame), at match start, in autoplay and
    while firing. A frame is flagged when its world region differs from both
    neighbours much more than they differ from each other (a stale, half-drawn
    or other-buffer frame), or when it is nearly all sky."""
    import subprocess as sp
    s = Session()
    outdir = SHOTS / 'flicker'
    outdir.mkdir(exist_ok=True)
    cap = sp.Popen(['powershell', '-NoProfile', '-NonInteractive', '-Command', '-'], stdin=sp.PIPE, stdout=sp.PIPE, text=True)
    cap.stdin.write(CAPTURE_PS % s.proc.pid + chr(10)); cap.stdin.flush()
    addr = s.sym['video_flip'] & ~1
    result, ok = {}, True

    def capture(path):
        cap.stdin.write(str(path) + chr(10)); cap.stdin.flush()
        cap.stdout.readline()

    def frames_at(tag, n):
        s.g.cmd(b'Z0,%x,2' % addr)
        paths = []
        for i in range(n):
            s.g.s.sendall(b'$c#63'); s.g._read_packet()                  # runs to the next video_flip
            p = outdir / ('%s-%03d.png' % (tag, i)); capture(p); paths.append(p)
            s.g.cmd(b'z0,%x,2' % addr); s.g.cmd(b's'); s.g.cmd(b'Z0,%x,2' % addr)   # step off the breakpoint
        s.g.cmd(b'z0,%x,2' % addr)
        return paths

    def analyse(tag, paths):
        nonlocal ok
        feats = []
        for p in paths:
            im = Image.open(p).convert('RGB')
            w, h = im.size
            world = im.crop((int(w * 0.05), int(h * 0.25), int(w * 0.95), int(h * 0.9))).resize((32, 20), Image.BILINEAR)
            px = list(world.getdata())
            feats.append(([sum(c) / 3 for c in px], sum(1 for r, g, b in px if b > r + 30 and b > 140) / len(px)))
        d = lambda a, b: sum(abs(x - y) for x, y in zip(feats[a][0], feats[b][0])) / len(feats[a][0])
        flagged = []
        for i in range(1, len(feats) - 1):
            a, b, c = d(i - 1, i), d(i, i + 1), d(i - 1, i + 1)
            if a > 25 and b > 25 and c < 0.5 * min(a, b):
                flagged.append(dict(frame=i, prev=round(a, 1), next=round(b, 1), around=round(c, 1)))
            if feats[i][1] > 0.85 and feats[i - 1][1] < 0.6:
                flagged.append(dict(frame=i, sky=round(feats[i][1], 2)))
        result[tag] = dict(frames=len(paths), flagged=flagged, max_step=round(max(d(i, i + 1) for i in range(len(feats) - 1)), 1))
        ok = ok and not flagged
        print(tag, result[tag])

    try:
        boot_to_menu(s, 'HALO')
        set_loadout(s, 1, 0)
        s.tap('A', after=0.6); s.keys(['START']); s.run(0.12); s.keys([])     # Quick Battle -> START: capture the match start
        analyse('start', frames_at('start', frames))
        s.autoplay(True); s.run(3.0)
        analyse('autoplay', frames_at('autoplay', frames))
        s.autoplay(False)
        place(s, 0, 15.79, 0.18, 14.4, 49152); s.u16('dbg_bot_fire', 1); place(s, 1, 10.79, 1.3, 11.9, 0)
        s.keys(['R']); s.run(1.0)
        analyse('firing', frames_at('firing', frames))
        s.keys([])
        print('flickercheck', 'OK' if ok else 'FLAGGED')
        (SHOTS / 'flicker.json').write_text(json.dumps(result, indent=2))
    finally:
        try:
            cap.stdin.write(chr(10)); cap.stdin.flush(); cap.wait(5)
        except Exception:
            cap.kill()
        s.close()
    return 0 if ok else 1


def skysweep(step=2048):
    """Turn through 360 degrees at pitch 0, full up, full down and at 8x zoom.
    Every view pixel that should show sky is predicted from the panorama
    (render.arm.c clear_sky: column, row, reflection above the top, clamp
    below) using the camera the frame was drawn with; rows that are sky across
    the view must match, including the two columns either side of the
    panorama's wrap (column 615 -> 0)."""
    pano = Image.open(ROOT / 'assets-local' / 'baked' / 'sky' / 'beavercreek_sky.png').convert('RGB')
    PW, PH, HZ = pano.width, pano.height, 80
    pp = pano.load()
    q = lambda c: tuple((v >> 3) << 3 for v in c)
    s = Session()
    out, ok = {}, True

    def row(r):
        if r < 0:
            r = -1 - r
        return PH - 1 if r >= PH else r

    def expected(yaw, pitch_px, focal):
        c0 = (yaw * PW) >> 16
        exp = [[None] * 120 for _ in range(80)]
        if focal == 86:
            col = c0 - 60
            if col < 0:
                col += PW
            for y in range(80):
                r = row(HZ - 40 - pitch_px + y)
                for x in range(120):
                    exp[y][x] = q(pp[(col + x) % PW, r])
            wrap = PW - col if col + 120 > PW else None
        else:
            stp = (86 * ((1 << 24) // focal)) >> 8
            u0 = (c0 << 16) - 60 * stp + (PW << 16)
            for y in range(80):
                r = row(HZ + (((y - 40 - pitch_px) * stp) >> 16))
                for x in range(120):
                    exp[y][x] = q(pp[((u0 + x * stp) >> 16) % PW, r])
            wrap = None
        return exp, wrap

    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 1, 0); set_profile(s,view_scale=0)
        start_quick_battle(s)
        place(s, 1, 40, 5, 40, 0, 1)
        # viewpoints with sky in view: south end of the creek (level / down / zoomed), blue base (looking up across the wrap)
        south, base = (15.79, -0.17, 6.9), (-4.21, 0.18, 11.9)
        configs = [('pitch0', 0, 0, south), ('up', 6396, 0, base), ('down', -6396, 0, south), ('zoom8', 0, 8, south)]
        seen_wrap = 0
        for tag, pitch, zoom, spot in configs:
            s.u16('dbg_view_pitch', pitch & 0xFFFF); s.u16('dbg_view_zoom', zoom)
            bad, sky_rows, wraps_checked, refl = [], 0, 0, 0
            for yaw in range(0, 65536, step):
                place(s, 0, spot[0], spot[1], spot[2], yaw, 1)
                s.run(0.35)
                cam = s.g.read(s.sym['camera'], 20)
                cyaw, ppx, foc = struct.unpack('<HhH', cam[12:18])
                foc = foc or 86
                img = Image.open(s.shot('sky-%s-%05d' % (tag, yaw), objs=False)).convert('RGB')
                ip = img.load()
                exp, wrap = expected(cyaw, ppx, foc)
                refl = max(refl, max(0, -(HZ - 40 - ppx)) if foc == 86 else 0)
                for y in range(80):
                    got = [q(ip[x * 4 + 1, y * 4 + 1]) for x in range(120)]
                    match = [max(abs(a - b) for a, b in zip(got[x], exp[y][x])) <= 24 for x in range(120)]
                    if sum(match) >= 24:
                        sky_rows += 1
                    # Where the sky shows 2 columns either side, the pixels between must be the
                    # predicted sky too (a wrap seam or a misplaced column would not be).
                    for x in range(2, 118):
                        if match[x - 2] and match[x + 2] and match[x - 1] != match[x + 1]:
                            continue                              # an edge of the world runs through here
                        if match[x - 2] and match[x + 2] and not match[x]:
                            bad.append(dict(yaw=cyaw, row=y, col=x, wrap=x in (wrap - 1, wrap) if wrap else False))
                    if wrap and 3 <= wrap <= 117 and all(match[wrap - 3:wrap + 3]):
                        wraps_checked += 1
            wrap_bad = [b for b in bad if b['wrap']]
            out[tag] = dict(sky_rows=sky_rows, wrap_rows_checked=wraps_checked, wrap_bad=len(wrap_bad), reflected_rows=refl,
                            bad=bad[:12], bad_count=len(bad))
            # isolated mismatches are thin foliage / world edges over the sky (reported); the wrap columns must be exact
            ok = ok and not wrap_bad
            seen_wrap += wraps_checked
            print(tag, {k: v for k, v in out[tag].items() if k != 'bad'}, bad[:3])
        s.u16('dbg_view_pitch', 0); s.u16('dbg_view_zoom', 0)
        ok = ok and seen_wrap > 0
        out['panorama_wrap_step_max'] = max(sum(abs(a - b) for a, b in zip(pp[0, y], pp[PW - 1, y])) for y in range(PH))
        print('skysweep', 'OK' if ok else 'FAILED', 'panorama wrap step max', out['panorama_wrap_step_max'])
        (SHOTS / 'skysweep.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


def projs(s):
    """Live projectiles: (index, type, owner, target, bounces, life, x, y, z) (game.c Proj, 32 bytes)."""
    raw = s.g.read(s.sym['proj'], 48 * 32)
    out = []
    for i in range(48):
        x, y, z = struct.unpack('<3i', raw[i * 32:i * 32 + 12])
        t, o, tg, b = raw[i * 32 + 24:i * 32 + 28]
        life = struct.unpack('<h', raw[i * 32 + 28:i * 32 + 30])[0]
        if t:
            out.append(dict(i=i, type=t, owner=o, target=tg, bounces=b, life=life, x=x / 4096, y=y / 4096, z=z / 4096))
    return out


def grenadetest():
    """Sticky plasma grenade end to end: thrown at a bot held 1.3 units ahead it
    must attach (bounces 1, target the bot), ride the bot when it is moved, and
    kill it on its fuse with the plasma-stick kill-feed icon. Then a frag for
    its trail and blast. Screenshots: nade-*.png."""
    s = Session()
    cx, cy, cz = -4.21, -0.22, 11.9                          # flat floor by the blue base: thrower and target on one level
    out, ok = {}, True

    def check(tag, cond, info):
        nonlocal ok
        out[tag] = dict(ok=bool(cond), **info); ok = ok and bool(cond)
        print('%-22s %s %s' % (tag, 'OK ' if cond else 'FAIL', info))

    def nades(f, p):
        s.g.write(s.sym['act'] + 51, bytes([f, p]))
    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 1, 0)
        start_quick_battle(s)
        place(s, 0, cx, cy + 0.4, cz, 16384); place(s, 1, cx + 0.75, cy + 1.5, cz, 49152)
        s.run(1.0)
        nades(0, 2)
        tick_tap(s, 'L', 2, after=0.05); s.shot('nade-plasma-flight')
        s.run(0.4)
        st = [p for p in projs(s) if p['type'] == 5]
        check('plasma-attached', any(p['bounces'] == 1 and p['target'] == 1 for p in st), dict(nades=st))
        s.shot('nade-plasma-stuck')
        place(s, 1, cx + 0.75, cy + 1.5, cz + 1.0, 49152)                   # move the bot: the grenade rides along
        place(s, 0, cx - 1.0, cy + 0.4, cz, yaw_to(cx - 1.0, cz, cx + 0.75, cz + 1.0)); s.run(0.4)   # step back and watch it
        b, st = actor(s, 1), [p for p in projs(s) if p['type'] == 5]
        d = min((abs(p['x'] - b['x']) + abs(p['z'] - b['z']) for p in st), default=99)
        check('plasma-rides', d < 0.5, dict(bot=[round(b['x'], 2), round(b['z'], 2)], nade=[(round(p['x'], 2), round(p['z'], 2)) for p in st]))
        s.shot('nade-plasma-ride')
        boom = False
        for _ in range(40):
            s.run(0.1)
            if not any(p['type'] == 5 for p in projs(s)):
                boom = True; s.shot('nade-plasma-explosion'); break
        nf = s.g.read(s.sym['nfeed'], 1)[0]
        feed = s.g.read(s.sym['feed'], 32)
        lines = [tuple(feed[k * 8:k * 8 + 3]) for k in range(min(nf, 4))]
        killed = any(v == 1 and ic == 12 for _, v, ic in lines)
        check('plasma-detonation-kill', boom and killed, dict(feed=lines))
        s.run(3.5)                                                            # bot respawns
        place(s, 1, 40, 5, 40, 0, 1)
        place(s, 0, cx, cy + 0.4, cz, 0)                                      # throw the frag into the open (+z)
        nades(2, 0); s.run(0.6)
        tick_tap(s, 'L', 2, after=0.2); s.shot('nade-frag-trail')
        fr = [p for p in projs(s) if p['type'] == 4]
        check('frag-thrown', len(fr) > 0, dict(frags=fr))
        for _ in range(40):
            s.run(0.1)
            if not any(p['type'] == 4 for p in projs(s)):
                s.shot('nade-frag-explosion'); s.run(0.25); s.shot('nade-frag-explosion-b'); break
        print('grenadetest', 'OK' if ok else 'FAILED')
        (SHOTS / 'grenadetest.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


def audiotap(seconds=10, tag='audiotap'):
    """Record the mixer's output blocks (224 samples per VBlank at 13379 Hz)
    for `seconds` of a match by the creek while firing, write build/shots/<tag>.wav
    and check: clipped samples (+127 / -128), discontinuities at block
    boundaries (a jump much larger than the signal's usual sample-to-sample
    step), silent gaps (>= 2 blocks of zeros in a match), and the slowest
    mixer run (cycles; VBlank interval is 280,896)."""
    import wave
    s = Session()
    N, TB = 224, struct.unpack('<H', s.g.read(s.sym['dbg_tap_blocks'], 2))[0]
    addr = s.sym['audiotap_full'] & ~1
    data = bytearray()
    seq = []                                   # per chunk: samples so far, current forest / stream permutation, start counters
    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 1, 0)
        start_quick_battle(s)
        place(s, 0, 14.0, -0.3, 12.0, 0, 3); place(s, 1, 40, 5, 40, 0, 1)   # on the creek bank, near the stream emitters
        s.run(2.5)                                                             # past the ambience fade-in
        s.g.write(s.sym['dbg_audio_cyc'], struct.pack('<I', 0))
        s.g.write(s.sym['dbg_tap_n'], struct.pack('<H', 0)); s.u16('dbg_audiotap', 1)
        s.g.cmd(b'Z0,%x,2' % addr)
        chunks = int(seconds * 13379 / (N * TB)) + 1
        for c in range(chunks):
            if c == chunks // 3:
                s.keys(['R'])                                                  # a third in: hold fire (AR)
            if c == 2 * chunks // 3:
                s.keys([])
            s.g.s.sendall(b'$c#63'); s.g._read_packet()
            data += s.g.read(s.sym['dbg_tapbuf'], N * TB)
            cur = s.g.read(s.sym['amb_cur'], 2); st = struct.unpack('<2H', s.g.read(s.sym['dbg_amb_starts'], 4))
            seq.append((len(data), cur[0], cur[1], st[0], st[1]))
            s.g.cmd(b'z0,%x,2' % addr); s.g.cmd(b's'); s.g.cmd(b'Z0,%x,2' % addr)
        s.g.cmd(b'z0,%x,2' % addr); s.u16('dbg_audiotap', 0)
        cyc = struct.unpack('<I', s.g.read(s.sym['dbg_audio_cyc'], 4))[0]
    finally:
        s.keys([]) if hasattr(s, 'g') else None
        s.close()
    smp = [b - 256 if b > 127 else b for b in data]
    with wave.open(str(SHOTS / (tag + '.wav')), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(1); w.setframerate(13379)
        w.writeframes(bytes((v + 128) & 0xFF for v in smp))
    clip = sum(1 for v in smp if v >= 127 or v <= -128)
    steps = sorted(abs(smp[i] - smp[i - 1]) for i in range(1, len(smp)) if i % N)
    typ = steps[int(len(steps) * 0.99)] if steps else 0
    disc = sum(1 for i in range(N, len(smp), N) if abs(smp[i] - smp[i - 1]) > max(24, 2 * typ))
    gaps, run = 0, 0
    for i in range(0, len(smp), N):
        z = all(v == 0 for v in smp[i:i + N])
        run = run + 1 if z else 0
        gaps += run == 2
    peak = max(abs(v) for v in smp) if smp else 0
    rms = (sum(v * v for v in smp) / max(1, len(smp))) ** 0.5
    # Permutation runs: (slot, perm, start sample); the shortest gap between two starts of the same permutation.
    gaps_rep = {}
    for slot in (0, 1):
        runs, last = [], None
        for at, f, st_, c0, c1 in seq:
            key = ((f, c0) if slot == 0 else (st_, c1))
            if key != last:
                runs.append((key[0], at)); last = key
        best = None
        for i in range(len(runs)):
            for j in range(i + 1, len(runs)):
                if runs[j][0] == runs[i][0]:
                    g = (runs[j][1] - runs[i][1]) / 13379
                    best = g if best is None or g < best else best
                    break
        gaps_rep['forest' if slot == 0 else 'stream'] = dict(order=[r[0] for r in runs], min_repeat_s=round(best, 1) if best else None)
    res = dict(samples=len(smp), permutations=gaps_rep, seconds=round(len(smp) / 13379, 2), clipped=clip, clipped_pct=round(100.0 * clip / max(1, len(smp)), 3),
               block_discontinuities=disc, step_p99=typ, silent_gaps=gaps, peak=peak, rms=round(rms, 1), mixer_cycles_max=cyc)
    print(json.dumps(res, indent=1))
    (SHOTS / (tag + '.json')).write_text(json.dumps(res, indent=2))
    return res


def savetest():
    """Match start from different saves: blank (0xFF) and zeroed SRAM, a v1
    profile, a v2 profile with old/garbage option bytes, and the current
    harness save. Each boots, starts a default Quick Battle with the default
    layout and checks after 6 s that the match runs with every actor alive or
    respawning, no game over and sane scores."""
    import shutil
    base = ROOT / 'build' / 'savetest'
    cases = {}
    blank = bytearray(b'\xff' * 32768); cases['blank-ff'] = blank
    cases['zero'] = bytearray(32768)
    v1 = bytearray(b'\xff' * 32768); v1[0:4] = b'HCE1'; v1[4] = 5; v1[5:12] = b'OLDNAME'; v1[12] = 0; cases['v1'] = v1
    v2 = bytearray(b'\xff' * 32768); v2[0x1000:0x1004] = b'HCE2'; v2[0x1004] = 7; v2[0x1005:0x100B] = b'KEVIN\x00'
    for k in range(0x1011, 0x1040): v2[k] = 0xFF                      # every option byte out of range (pre-layout saves)
    cases['v2-garbage'] = v2
    v2b = bytearray(v2); v2b[0x1011:0x101A] = bytes([0, 5, 0, 3, 1, 1, 1, 0, 0]); v2b[0x101A] = 0   # a 20:27-era v2 save
    cases['v2-old'] = v2b
    cur = ROOT / 'build' / 'halo-ce-gba-quick-battle.sav'
    if cur.is_file():
        cases['harness-save'] = bytearray(cur.read_bytes())
    out, ok = {}, True
    global ROM, ELF
    rom0, elf0 = ROM, ELF
    try:
        for name, data in cases.items():
            d = base / name
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy(rom0, d / rom0.name); shutil.copy(elf0, d / elf0.name)
            (d / (rom0.stem + '.sav')).write_bytes(bytes(data))
            ROM, ELF = d / rom0.name, d / elf0.name
            s = Session()
            try:
                s.run(2.5); s.tap('START', after=0.6)
                s.tap('A', after=0.6); s.tap('START', after=2.0)
                s.run(6.0)
                nact = struct.unpack('<i', s.g.read(s.sym['nact'], 4))[0]
                go = struct.unpack('<i', s.g.read(s.sym['game_over'], 4))[0]
                running = s.u16('match_running')
                acts = []
                for k in range(max(0, min(nact, 4))):
                    raw = s.g.read(s.sym['act'] + k * ACTOR_SIZE, 36)
                    acts.append(dict(alive=raw[34], health=struct.unpack('<h', raw[30:32])[0]))
                st = stack_report(s)
                s.shot('save-%s' % name)
                good = running == 1 and go == 0 and 2 <= nact <= 4 and st['free_min'] >= STACK_MIN_FREE
                out[name] = dict(ok=good, nact=nact, game_over=go, running=running, actors=acts, stack=st)
                ok = ok and good
                print('%-14s %s nact=%d game_over=%d running=%d stack_free=%d' % (name, 'OK  ' if good else 'FAIL', nact, go, running, st['free_min']))
            finally:
                s.close()
    finally:
        ROM, ELF = rom0, elf0
    (SHOTS / 'savetest.json').write_text(json.dumps(out, indent=2))
    print('savetest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


WALL_KINDS = ['none', 'hitscan', 'pellet', 'melee', 'splash', 'projectile', 'flame']


def bank_walks(s):
    """Scripted walks and jumps along both creek banks (fall-through repro)."""
    s.autoplay(False)
    # nav-node spots on both banks and in the bed (x, floor y, z), facing across the creek
    spots = [(10.79, 0.33, 14.4), (10.79, -0.22, 11.9), (13.29, -0.7, 6.9), (13.29, -0.69, 9.4), (15.79, -0.57, 6.9),
             (15.79, -0.27, 9.4), (18.29, -0.22, 11.9), (18.29, -0.22, 14.4), (18.29, -0.27, 16.9), (13.29, -0.47, 16.9)]
    for x, y, z in spots:
        for yaw in ((16384, 49152) if 12 < x < 17 else ((16384,) if x < 14 else (49152,))):
            place(s, 0, x, y + 0.4, z, yaw); s.run(0.5); unplace(s, 0)
            for _ in range(3):                        # run off the edge, jumping
                s.keys(['UP', 'B']); s.run(0.12); s.keys(['UP']); s.run(0.4)
            s.keys(['UP', 'R']); s.run(0.6); s.keys(['UP', 'L']); s.run(0.6)
            s.keys(['DOWN', 'B']); s.run(0.5); s.keys([])
            place(s, 0, x, y + 0.4, z, (yaw + 16384) & 0xFFFF); s.run(0.4); unplace(s, 0)   # along the bank
            s.keys(['UP']); s.run(1.0); s.keys(['UP', 'B']); s.run(0.15); s.keys(['UP']); s.run(0.6); s.keys([])
    s.autoplay(True)


def walltest(seconds=120, scripted=False):
    """Bot autoplay (3 bots, heroic, score 50) with every damaging hit audited:
    a hit whose source cannot see the victim at feet+step, chest or head counts
    as through a wall. Fails if any were seen; dumps the last 16."""
    s = Session()
    try:
        boot_to_menu(s)
        s.g.write(s.sym['setup'], bytes([3, 2, 50]))
        s.u16('dbg_walltest', 1)
        start_quick_battle(s)
        s.autoplay(True)
        if scripted:
            bank_walks(s)
        t = 0
        while t < seconds:
            s.run(5.0); t += 5
            if not in_match(s):
                break
        n = s.u16('dbg_wallhits')
        stuck = s.u16('dbg_stuck')
        s.shot('walltest-end')
        raw = s.g.read(s.sym['dbg_wallhit_log'], 16 * 20)
        recs = []
        for i in range(min(n, 16)):
            k, at, vi, wp, fx, fy, fz, vx, vy, vz, amt, tk = struct.unpack_from('<4B7hH', raw, i * 20)
            recs.append(dict(kind=WALL_KINDS[k] if k < len(WALL_KINDS) else k, attacker=at, victim=vi, weapon=wp,
                             src=[round(fx / 256, 2), round(fy / 256, 2), round(fz / 256, 2)],
                             victim_pos=[round(vx / 256, 2), round(vy / 256, 2), round(vz / 256, 2)], amount=amt, tick=tk))
        falls = s.u16('dbg_falls'); saves = s.u16('dbg_fall_saves') if 'dbg_fall_saves' in s.sym else 0
        fr = s.g.read(s.sym['dbg_fall_log'], 32 * 12)
        fall_log = [list(struct.unpack_from('<5h2B', fr, i * 12)) for i in range(32)] if falls else []
        res = dict(ok=n == 0 and falls == 0, seconds=t, wallhits=n, stuck_events=stuck, falls=falls, fall_saves=saves,
                   records=recs, last_fall=[dict(x=r[0] / 256, y=r[1] / 256, z=r[2] / 256, vy=r[3], floor=r[4] / 256 if r[6] else None,
                                                 on_ground=r[5]) for r in fall_log])
        print(json.dumps(res, indent=1))
        (SHOTS / 'walltest.json').write_text(json.dumps(res, indent=1))
        return 0 if res['ok'] else 1
    finally:
        s.close()


REP_TICKS = 1024
REP_HASHES = REP_TICKS // 30 + 2
REP_KEYS = ['seed', 'nhumans', 'bots', 'difficulty', 'score_limit', 'ticks', 'nhash0', 'nhash1', 'nhash2',
            'pass', 'sync_checks', 'resends']


def rep_info(s):
    return dict(zip(REP_KEYS, s.u32s('rep_info', len(REP_KEYS))))


# Button layouts (profile.layout): HALO (default) R fire, START+SELECT pause;
# CLASSIC A fire, START pause. Legacy modes pin CLASSIC so their scripts stay valid.
def set_layout(s, name):
    s.layout = name
    s.g.write(s.sym['profile'] + PROFILE_OFF['layout'], bytes([0 if name == 'HALO' else 1]))


def tick_tap(s, name, ticks, after=0.5):
    """Hold a key for exactly `ticks` input ticks (game-side dbg_tap_*), whatever the GDB timing."""
    s.g.write(s.sym['dbg_tap_mask'], struct.pack('<H', KEYS[name]))
    s.g.write(s.sym['dbg_tap_ticks'], struct.pack('<H', ticks if ticks else 0x8000))   # 0: edge only
    for _ in range(40):
        s.run(getattr(s,'poll_quantum',0.1))
        if s.u16('dbg_tap_ticks') == 0:
            break
    else:raise RuntimeError('Injected tap was not consumed: '+name)
    # Tap/use acts on release. The counter reaches zero during the last held
    # input frame; wait for the following input sample before moving a fixture.
    if ticks and name in ('START','SELECT'):
        for _ in range(20):
            s.run(0.5)
            if not s.u16('key_held')&KEYS[name]:break
        else:raise RuntimeError('Injected tap release was not consumed: '+name)
    s.run(after)


def fire_key(s):
    return 'R' if getattr(s, 'layout', 'HALO') == 'HALO' else 'A'


def open_pause(s):
    if getattr(s, 'layout', 'HALO') == 'HALO':
        s.keys(['START']); s.run(0.08); s.keys(['START', 'SELECT']); s.run(0.15); s.keys([]); s.run(0.4)
    else:
        s.tap('START', after=0.4)


def quit_match(s):
    """Pause -> QUIT (solo pause menu: RESUME, RESTART, CONTROLS, QUIT)."""
    open_pause(s); s.tap('DOWN'); s.tap('DOWN'); s.tap('DOWN'); s.tap('A', after=1.0)


def boot_to_menu(s, layout='CLASSIC'):
    """Title -> main menu. Debug flags live in .bss: write them after this (crt0 clears it at boot)."""
    title_past(s)
    set_layout(s, layout)


def title_past(s):
    """Press START on the title until menu.c's title_done is set (a single tap was sometimes lost at boot)."""
    s.run(2.5)
    td = next((v for k, v in s.sym.items() if k.startswith('title_done')), None)
    for _ in range(6):
        s.tap('START', after=0.8)
        if td is None or s.g.read(td, 1)[0]:
            return


def map_index(name):
    """HCE_MAP: a map_table index or cook name (build/gen/map_pack.json order)."""
    if name.isdigit():
        return int(name)
    keys = [m['map'] for m in json.loads((GEN / 'map_pack.json').read_text())['maps']]
    return keys.index(name)


def start_quick_battle(s):
    """Main menu (MULTIPLAYER focused) -> Quick Battle -> START (map: HCE_MAP, default map 0).
    START is pressed again until the match runs: the first press on the setup screen is
    sometimes not seen (seen on 9388a9fc too), which left whole tests running in the menu."""
    s.tap('A', after=0.6)
    pick_map(s)
    for _ in range(6):
        s.tap('START', after=2.0)
        for _ in range(6):
            if in_match(s):
                return
            s.run(0.5)


def press_start(s):
    """START on the Quick Battle setup until the match runs (see start_quick_battle)."""
    for _ in range(6):
        s.tap('START', after=2.0)
        for _ in range(6):
            if in_match(s):
                return
            s.run(0.5)


def pick_map(s):
    if os.environ.get('HCE_MAP'):
        s.g.write(s.sym['setup'] + 6, bytes([map_index(os.environ['HCE_MAP'])]))   # MatchSetup.map


def in_match(s):
    return s.u16('match_running') != 0


def wait_match_end(s, limit=180):
    """Poll until match_run has returned to the menus."""
    t = 0
    while t < limit:
        s.run(2.0); t += 2
        if not in_match(s):
            s.run(0.5)
            return t
    raise RuntimeError('match did not finish in %d s' % limit)


# ---- motion aim, controls page, aim assist, rumble (docs/MOTION-AND-AIM.md)
MGBA_CONFIG = MGBA.parent / 'config.ini'
# mGBA game override (config.ini, game code HCQB): hardware is a GPIODevice
# bitmask (RTC 1, RUMBLE 2, LIGHT_SENSOR 4, GYRO 8, TILT 16). mGBA serves the
# tilt registers only when the save type is not SRAM/Flash, so the override
# also sets EEPROM (the SRAM profile then does not persist in that run).
# The section is [override.HCQB] (checked: 0.10.5 ignores a [gba.override.HCQB] section).
SENSOR_OVERRIDE = '\n[override.HCQB]\nsavetype=EEPROM\nhardware=26\n'
PROFILE_OFF = dict(armor=0, motion_mode=13, motion_sens=14, invert_y=15, aim_assist=16, aim_slowdown=17, auto_pitch=18, rumble=19,
                   motion_sim=20, layout=21,ground_detail=26,view_scale=27)
MOTION_KEYS = ['has_tilt', 'has_gyro', 'has_rumble', 'rumble', 'probed', 'gpio_probed', 'injected']


def motion_state(s):
    raw = s.g.read(s.sym['motion'], 20)
    st = dict(zip(MOTION_KEYS, raw[:7]))
    st.update(zip(['tilt_x', 'tilt_y', 'gyro_z', 'tilt_cx', 'tilt_cy', 'gyro_c'], struct.unpack_from('<6h', raw, 8)))
    return st


def set_profile(s, **kv):
    for k, v in kv.items():
        s.g.write(s.sym['profile'] + PROFILE_OFF[k], bytes([v]))


def inject(s, on, tx=0, ty=0, gz=0):
    s.g.write(s.sym['dbg_motion'], struct.pack('<4h', 1 if on else 0, tx, ty, gz))


def aim_state(s):
    v = struct.unpack('<8h', s.g.read(s.sym['dbg_aim'], 16))
    return dict(pitch=v[0], yaw=v[1] & 0xFFFF, pitch_px=v[2], turn_sent=v[3], on_target=v[4], pitch_sent=v[5], target=v[6])


def open_controls_page(s):
    """Main menu (MULTIPLAYER focused) -> SETTINGS -> CONTROLS."""
    s.tap('DOWN'); s.tap('DOWN'); s.tap('A', after=0.6); s.tap('DOWN'); s.tap('A', after=0.8)


def with_sensor_override(fn):
    """Run fn() with the mGBA sensor override in config.ini, restoring the file after."""
    orig = MGBA_CONFIG.read_bytes()
    try:
        MGBA_CONFIG.write_bytes(orig + SENSOR_OVERRIDE.encode())
        return fn()
    finally:
        MGBA_CONFIG.write_bytes(orig)


def sensors():
    """Detection: plain SRAM cart (nothing found, SRAM alias range intact) and
    the mGBA override with tilt + gyro + rumble (all found, rumble pulses)."""
    res = {}
    s = Session()
    try:
        boot_to_menu(s)
        # Mark the SRAM bytes the tilt registers alias: the probe must restore them.
        marks = {a: (0x30 + i) for i, a in enumerate((0x0000, 0x0100, 0x0200, 0x0300, 0x0400, 0x0500))}
        for a, v in marks.items():
            s.g.write(0x0E000000 + a, bytes([v]))
        prof_before = s.g.read(0x0E001000, 24)
        open_controls_page(s); s.shot('c1-controls-plain-off')
        before = motion_state(s)
        s.tap('RIGHT', after=0.6); s.shot('c2-controls-plain-gyro')   # MOTION AIM -> GYRO TURN: full probe
        after = motion_state(s)
        kept = all(s.g.read(0x0E000000 + a, 1)[0] == v for a, v in marks.items())
        s.tap('LEFT', after=0.3); s.tap('B', after=0.6)                # back: OFF, saved
        prof_after = s.g.read(0x0E001000, 24)
        res['plain'] = dict(before=before, after=after, sram_alias_restored=kept, profile_magic=prof_after[:4].decode('latin1'),
                            profile_kept=prof_before[4:13] == prof_after[4:13])
    finally:
        s.close()

    def overridden():
        out = {}
        s = Session()
        try:
            boot_to_menu(s)
            out['boot'] = motion_state(s)                              # rumble on: GPIO-only probe at boot
            open_controls_page(s); s.shot('c3-controls-sensors-off')
            s.tap('RIGHT'); s.tap('RIGHT', after=0.6); s.shot('c4-controls-sensors-tilt-look')   # TILT LOOK: full probe
            out['probed'] = motion_state(s)
            s.hold(['START'], 1.4); s.shot('c5-controls-calibrated')
            out['calibrated'] = motion_state(s)
            s.tap('B', after=0.6); s.tap('B', after=0.6)               # controls -> settings -> main menu (SETTINGS)
            # Rumble in a match: pulses while firing, off when released and when paused.
            s.tap('UP'); s.tap('UP', after=0.3)                        # back to MULTIPLAYER
            start_quick_battle(s)
            place(s, 1, 40, 5, 40, 0, 1)                               # bot parked out of the way
            s.run(1.0)
            samples = []
            s.shot('c6-rumble-match')
            s.keys(['A'])
            t0 = s.u32s('tick', 1)[0]
            for _ in range(20):
                s.run(0.1); samples.append(motion_state(s)['rumble'])
            out['firing_ticks'] = s.u32s('tick', 1)[0] - t0
            s.shot('c7-rumble-firing')
            s.keys([])
            idle = []
            for _ in range(10):
                s.run(0.1); idle.append(motion_state(s)['rumble'])
            s.keys(['A']); s.run(0.1); s.keys(['START']); s.run(0.1); s.keys([]); s.run(0.4)
            paused = motion_state(s)['rumble']
            s.tap('START', after=0.4)
            out['rumble'] = dict(firing=samples, after_release=idle, paused=paused)
            unplace(s, 0); unplace(s, 1)
        finally:
            s.close()
        return out
    res['override'] = with_sensor_override(overridden)
    o = res['override']
    res['ok'] = (not res['plain']['after']['has_tilt'] and not res['plain']['after']['has_gyro'] and res['plain']['sram_alias_restored']
                 and o['probed']['has_tilt'] == 1 and o['probed']['has_gyro'] == 1 and o['probed']['has_rumble'] == 1
                 and any(o['rumble']['firing']) and not o['rumble']['after_release'][-1] and not o['rumble']['paused'])
    print(json.dumps(res, indent=1))
    (SHOTS / 'sensors.json').write_text(json.dumps(res, indent=1))
    if not res['ok']:
        raise SystemExit('sensors FAILED')


def motion_mapping():
    """Synthetic tilt / gyro through dbg_motion -> turn and pitch in the sim,
    pitch views, the pause CONTROLS page, aim slowdown on a held target."""
    s = Session()
    res = {}
    try:
        boot_to_menu(s)
        start_quick_battle(s)
        sp = struct.unpack('<4h', s.g.read(s.sym['world_spawns'], 8))
        x0, y0, z0, yaw0 = sp[0] / 256, sp[1] / 256, sp[2] / 256, sp[3]
        cx, cy, cz = 15.79, -0.22, 14.4                     # map centre, looking down the creek toward -x
        place(s, 1, 40, 5, 40, 0, 1)
        place(s, 0, cx, cy + 0.4, cz, 49152); s.run(0.8); unplace(s, 0); s.run(0.3)
        set_profile(s, motion_mode=2, motion_sens=5, invert_y=0)   # TILT LOOK
        inject(s, True, 0, 0, 0); s.run(0.5); s.shot('p0-level'); res['level'] = aim_state(s)
        inject(s, True, 0, -256, 0); s.run(1.0); s.shot('p1-pitch-up'); res['up'] = aim_state(s)
        inject(s, True, 0, 256, 0); s.run(1.2); s.shot('p2-pitch-down'); res['down'] = aim_state(s)
        inject(s, True, 0, -128, 0); s.run(0.8); res['half_up'] = aim_state(s)
        set_profile(s, invert_y=1); s.run(0.8); res['half_up_inverted'] = aim_state(s); set_profile(s, invert_y=0)
        set_profile(s, motion_sens=10); s.run(0.8); res['half_up_sens10'] = aim_state(s); set_profile(s, motion_sens=5)
        # Zoomed (pistol 2x would need the radial; check the sky/culling at full pitch from another spot instead)
        bx, by, bz = -4.21, -0.22, 11.9                     # outside the blue base, facing it
        place(s, 0, bx, by + 0.4, bz, yaw_to(bx, bz, -0.9, 13.8)); s.run(0.8)
        inject(s, True, 0, -300, 0); s.run(1.0); s.shot('p3-base-pitch-up'); res['base_up'] = aim_state(s)
        inject(s, True, 0, 300, 0); s.run(1.2); s.shot('p4-base-pitch-down'); res['base_down'] = aim_state(s)
        inject(s, True, 0, 0, 0); s.run(1.0); s.shot('p4b-base-level')
        unplace(s, 0)
        # TILT FULL: right side down turns right past the dead zone
        set_profile(s, motion_mode=3)
        inject(s, True, 240, 0, 0); s.run(0.3); a = aim_state(s); s.run(1.0); b = aim_state(s)
        res['tilt_full_turn'] = dict(turn_sent=b['turn_sent'], yaw_per_s=((b['yaw'] - a['yaw']) & 0xFFFF), pitch=b['pitch'])
        inject(s, True, 30, 0, 0); s.run(0.5); a = aim_state(s); s.run(1.0); b = aim_state(s)
        res['tilt_full_deadzone'] = dict(turn_sent=b['turn_sent'], yaw_per_s=((b['yaw'] - a['yaw']) & 0xFFFF))
        # GYRO TURN
        set_profile(s, motion_mode=1)
        inject(s, True, 0, 0, -200); s.run(0.3); a = aim_state(s); s.run(1.0); b = aim_state(s)
        res['gyro_turn'] = dict(turn_sent=b['turn_sent'], yaw_per_s=-(((a['yaw'] - b['yaw']) & 0xFFFF)), pitch=b['pitch'])
        # Motion off: the pitch auto-levels
        set_profile(s, motion_mode=2); inject(s, True, 0, -256, 0); s.run(0.8)
        set_profile(s, motion_mode=0); inject(s, False); s.run(0.2); res['autolevel_0.2s'] = aim_state(s)
        s.run(1.5); res['autolevel_1.7s'] = aim_state(s)
        # Aim slowdown + on-target: a held bot 3 units ahead; turn right with the D-pad
        import math
        place(s, 0, cx, cy + 0.4, cz, 49152); s.run(0.6)
        yaw = 49152 / 65536 * 2 * math.pi
        place(s, 1, cx + 3 * math.sin(yaw), cy + 1.0, cz + 3 * math.cos(yaw), 16384, 3); s.run(0.8)
        unplace(s, 0)
        turns = []
        s.keys(['RIGHT'])
        for _ in range(6):
            s.run(0.15); turns.append(aim_state(s))
        s.keys([])
        res['slowdown'] = [dict(turn_sent=t['turn_sent'], on_target=t['on_target'], target=t['target']) for t in turns]
        set_profile(s, aim_slowdown=0)
        place(s, 0, cx, cy + 0.4, cz, 49152); s.run(0.5); unplace(s, 0)
        turns = []
        s.keys(['RIGHT'])
        for _ in range(6):
            s.run(0.15); turns.append(aim_state(s))
        s.keys([])
        res['no_slowdown'] = [dict(turn_sent=t['turn_sent'], on_target=t['on_target']) for t in turns]
        set_profile(s, aim_slowdown=1)
        # Rotational tracking (HIGH): the held bot steps sideways, no input from us
        place(s, 0, cx, cy + 0.4, cz, 49152); s.run(0.5); unplace(s, 0)
        bx0, bz0 = cx + 3 * math.sin(yaw), cz + 3 * math.cos(yaw)
        track = []
        for k in range(8):
            off = 0.06 * k
            place(s, 1, bx0 + off * math.cos(yaw), cy + 1.0, bz0 - off * math.sin(yaw), 16384, 1)
            s.run(0.15); track.append(aim_state(s))
        res['tracking'] = [dict(turn_sent=t['turn_sent'], on_target=t['on_target'], yaw=t['yaw']) for t in track]
        # Pause -> CONTROLS overlay and the button guide
        place(s, 0, cx, cy + 0.4, cz, 49152); s.run(0.3)
        set_profile(s, motion_mode=2); inject(s, True, 12, -40, 0)
        s.tap('START', after=0.4); s.shot('p5-pause-menu')
        s.tap('DOWN'); s.tap('DOWN'); s.tap('A', after=0.5); s.shot('p6-pause-controls'); s.real_shot('p6-pause-controls')
        s.tap('DOWN'); s.tap('DOWN'); s.tap('DOWN', after=0.3); s.shot('p7-pause-controls-assist')
        s.tap('R', after=0.4); s.shot('p8-pause-guide'); s.real_shot('p8-pause-guide')
        s.tap('B', after=0.3); s.tap('B', after=0.3); s.shot('p9-pause-back')
        s.tap('START', after=0.6); s.shot('p10-resumed')
        inject(s, False); set_profile(s, motion_mode=0)
        unplace(s, 0); unplace(s, 1)
    finally:
        s.close()
    print(json.dumps(res, indent=1))
    (SHOTS / 'motion.json').write_text(json.dumps(res, indent=1))



STACK_TOP = 0x03007F00          # __sp_usr (devkitARM gba_cart.ld)
STACK_PAINT = 0x5AC3A55C        # sys.c stack_paint
STACK_MIN_REGION = 3 * 1024    # IWRAM left for the user stack (link ISRs run on it too)
STACK_MIN_FREE = 768            # and never used, at the deepest point measured


def stack_report(s):
    """Deepest user-stack use since boot (sys.c paints the free IWRAM), and what is left."""
    lo = s.sym['__iwram_overlay_end']
    raw = s.g.read(lo, STACK_TOP - lo)
    words = struct.unpack('<%dI' % (len(raw) // 4), raw)
    untouched = 0
    while untouched < len(words) and words[untouched] == STACK_PAINT:
        untouched += 1
    return dict(region=STACK_TOP - lo, peak=STACK_TOP - (lo + untouched * 4), free_min=untouched * 4)


def act_off(s):
    """game.c dbg_actor_off (ROM): sizeof(Actor), then camo, camo_reveal, overshield, os_charge, shield, target, alive."""
    keys = ['size', 'camo', 'camo_reveal', 'overshield', 'os_charge', 'shield', 'target', 'alive', 'health', 'bloom', 'spin', 'needles_stuck']
    return dict(zip(keys, struct.unpack('<12H', s.g.read(s.sym['dbg_actor_off'], 24))))


def actor_field(s, off, k, name, fmt=None):
    fmt = fmt or ('<b' if name == 'target' else '<B' if name in ('alive', 'bloom', 'spin') else '<h')
    return struct.unpack(fmt, s.g.read(s.sym['act'] + k * off['size'] + off[name], struct.calcsize(fmt)))[0]


def powertest():
    """Active camo and overshield, CE behaviour (dbg_power hands them out):
    a camouflaged bot refracts, is revealed by damage and fades back; this
    console's camouflaged viewmodel is a semi-transparent OBJ; a held bot that
    sees us unflagged cannot see us camouflaged at 5 units until we fire;
    the overshield charges to 3x in ~3 s, shows the red/green HUD layers and
    drains slowly; a bot with it shows the orange shell and hit flares.
    Screenshots: power-*.png."""
    s = Session()
    cx, cy, cz = -4.21, -0.22, 11.9
    out, ok = {}, True

    def check(tag, cond, info):
        nonlocal ok
        out[tag] = dict(ok=bool(cond), **info); ok = ok and bool(cond)
        print('%-26s %s %s' % (tag, 'OK ' if cond else 'FAIL', info))
    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 1, 0)
        start_quick_battle(s)
        off = act_off(s)
        check('actor-size', off['size'] == ACTOR_SIZE, dict(size=off['size'], harness=ACTOR_SIZE))
        af = lambda k, n: actor_field(s, off, k, n)

        def power(k, kind):
            s.u16('dbg_power', kind | (k << 8)); s.run(0.1)
        # ---- camouflaged bot: refraction, reveal on damage, fade back
        place(s, 0, cx, cy + 0.4, cz, 0); place(s, 1, cx, cy + 1.5, cz + 3.0, 32768)
        s.run(1.0)
        power(1, 1); s.run(0.3)
        check('bot-camo', af(1, 'camo') > 1200, dict(camo=af(1, 'camo'), reveal=af(1, 'camo_reveal')))
        s.shot('power-camo-bot')
        s.keys(['R']); s.run(0.2); s.keys([]); s.run(0.05)
        rev = af(1, 'camo_reveal')
        check('camo-reveal-on-damage', rev > 0, dict(reveal=rev, shield=af(1, 'shield')))
        s.shot('power-camo-revealed')
        s.run(0.7); s.shot('power-camo-fading')
        s.run(1.5)
        check('camo-fades-back', af(1, 'camo_reveal') == 0 and af(1, 'camo') > 0, dict(reveal=af(1, 'camo_reveal'), camo=af(1, 'camo')))
        s.shot('power-camo-full')
        s.g.write(s.sym['act'] + off['size'] + off['camo'], struct.pack('<h', 0))
        # ---- bot perception: sees us plain at 5 units, not camouflaged, again once we fire
        place(s, 1, cx, cy + 1.5, cz + 5.0, 32768); s.run(1.0)
        seen_plain = af(1, 'target')
        power(0, 1); s.run(0.2)
        place(s, 0, cx, cy + 0.4, cz, 32768)                       # face away from the bot
        tg = []
        for _ in range(8):
            s.run(0.25); tg.append(af(1, 'target'))
        io = s.g.read(0x04000050, 4)
        bldcnt, bldalpha = struct.unpack('<2H', io)
        oam = s.g.read(0x07000000, 1024)
        semi = sum(1 for i in range(128) if (struct.unpack_from('<H', oam, i * 8)[0] >> 8) & 3 != 2 and
                   (struct.unpack_from('<H', oam, i * 8)[0] >> 10) & 3 == 1)
        check('viewmodel-translucent', semi > 0 and bldcnt & 0x0400, dict(semi_objs=semi, bldcnt='%04x' % bldcnt, bldalpha='%04x' % bldalpha))
        place(s, 0, cx, cy + 0.4, cz, 0); s.run(0.3)
        s.shot('power-camo-viewmodel'); s.real_shot('power-camo-viewmodel')   # OBJ blending shows only in the real window
        place(s, 0, cx, cy + 0.4, cz, 32768); s.run(0.3)
        hidden = all(t != 0 for t in tg)
        s.keys(['R']); s.run(0.4); s.keys([])
        tg2 = []
        for _ in range(4):
            s.run(0.15); tg2.append(af(1, 'target'))
        check('bot-blind-to-camo', seen_plain == 0 and hidden and 0 in tg2, dict(plain=seen_plain, camo=tg, after_fire=tg2))
        s.g.write(s.sym['act'] + off['camo'], struct.pack('<h', 0))
        # ---- overshield on this console's player: 3 s charge to 3x, HUD layers, slow drain
        place(s, 1, 40, 5, 40, 0, 1)
        power(0, 2)
        curve = []
        for _ in range(10):
            s.run(0.4); curve.append((af(0, 'shield'), af(0, 'overshield'), af(0, 'os_charge')))
            if len(curve) == 3:
                s.shot('power-os-hud-charging')
        full_at = next((i for i, c in enumerate(curve) if c[1] == 200), None)
        check('overshield-charge-3x', full_at is not None and 4 <= full_at <= 9, dict(curve=curve, full_after_s=None if full_at is None else round(0.5 + full_at * 0.4, 1)))
        s.shot('power-os-hud-full')
        s.run(4.0)
        os_late = af(0, 'overshield')
        check('overshield-decays', 170 <= os_late < 200, dict(after_4s=os_late))
        # a hit drains the layers top down: the green layer first
        place(s, 1, cx, cy + 1.5, cz + 3.0, 32768); s.u16('dbg_bot_fire', 1)
        place(s, 0, cx, cy + 0.4, cz, 0)
        s.run(0.8); s.u16('dbg_bot_fire', 0); s.run(0.1)
        hit_os = af(0, 'overshield')
        check('overshield-absorbs', hit_os < os_late and af(0, 'shield') == 100, dict(overshield=hit_os, shield=af(0, 'shield')))
        s.shot('power-os-hud-hit')
        # ---- bot with overshield: the shell, charge sparkles, hit flares
        power(1, 2); s.run(0.6); s.shot('power-os-bot-charging')
        s.run(3.0); s.shot('power-os-bot')
        check('bot-overshield', af(1, 'overshield') >= 190, dict(overshield=af(1, 'overshield')))
        s.keys(['R']); s.run(0.12); s.shot('power-os-bot-hit'); s.keys([]); s.run(0.3)
        st = stack_report(s)
        check('stack', st['region'] >= 3072 and st['free_min'] >= 768, st)
        print('powertest', 'OK' if ok else 'FAILED')
        (SHOTS / 'powertest.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


def give_weapon(s, w, mag):
    """Actor 0 holds weapon w (game.c W_*) in slot 0 with `mag` loaded."""
    s.g.write(s.sym['act'] + ACT_OFF['weapon'], bytes([w, 255]))
    s.g.write(s.sym['act'] + ACT_OFF['mag'], struct.pack('<2h', mag, 0))
    s.g.write(s.sym['act'] + ACT_OFF['cur'], bytes([0]))


def fx_types(s):
    """Active effects (game.c Fx, 16 bytes: x, y, z, type, frame, timer, active)."""
    raw = s.g.read(s.sym['fx'], 24 * 16)
    return [raw[i * 16 + 12] for i in range(24) if raw[i * 16 + 15]]


def suicidetest():
    """Suicide penalty (Quick Battle SUICIDE row, saved in the profile): with
    the default ON a fall death costs the player a kill (CE Slayer), with OFF
    it does not. ON is the boot default; OFF is set through the menu row (UP
    from START GAME, then RIGHT), which also saves it to SRAM v2 byte 26."""
    K_Y, K_VY, K_GROUND, K_KILLS, K_DEATHS = 4, 16, 36, 78, 80     # Actor offsets (game.c)
    s = Session()
    out, ok = {}, True
    try:
        boot_to_menu(s, 'HALO')
        for want in (1, 0):
            s.tap('A', after=0.6)                          # Quick Battle setup
            cur = s.g.read(s.sym['setup'] + 7, 1)[0]
            if cur != want:
                tick_tap(s, 'UP', 2, 0.3); tick_tap(s, 'UP', 2, 0.3); tick_tap(s, 'RIGHT', 2, 0.3)   # START GAME -> LADDERS -> SUICIDE row, toggle
            got = s.g.read(s.sym['setup'] + 7, 1)[0]
            s.shot('suicide-setup-%s' % ('on' if want else 'off'))
            set_loadout(s, 1, 0, bots=1)
            press_start(s)
            s.run(1.0)
            a0 = struct.unpack('<2h', s.g.read(s.sym['act'] + K_KILLS, 4))
            for _ in range(10):                            # drop the player far below the map (fall death)
                s.g.write(s.sym['act'] + K_Y, struct.pack('<i', -120 * 4096))
                s.g.write(s.sym['act'] + K_VY, struct.pack('<i', 0))
                s.g.write(s.sym['act'] + K_GROUND, bytes([0]))
                s.run(0.1)
                if struct.unpack('<h', s.g.read(s.sym['act'] + K_DEATHS, 2))[0] > a0[1]:
                    break
            s.run(0.5)
            a1 = struct.unpack('<2h', s.g.read(s.sym['act'] + K_KILLS, 4))
            sram = None
            try:
                sram = s.g.read(0x0E00101A, 1)[0]
            except Exception:
                pass
            good = got == want and a1[1] == a0[1] + 1 and a1[0] == a0[0] - (1 if want else 0) and (sram is None or (sram == 2) == (not want))    # 2 = OFF; ON may be unsaved (0xFF / 0 read as ON)
            out['on' if want else 'off'] = dict(ok=good, setting=got, kills=[a0[0], a1[0]], deaths=[a0[1], a1[1]], sram_byte=sram)
            ok = ok and good
            print('%-4s %s setting=%d kills %d -> %d deaths %d -> %d sram=%s' % ('on' if want else 'off', 'OK  ' if good else 'FAIL', got, a0[0], a1[0], a0[1], a1[1], sram))
            quit_match(s); s.run(0.6)
    finally:
        s.close()
    (SHOTS / 'suicidetest.json').write_text(json.dumps(out, indent=2))
    print('suicidetest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def loadouttest(maps=None):
    """All ten weapons on every map: each Quick Battle starting weapon (GUN 1,
    GUN 2 = NONE) spawns in the hand on each map and fires (magazine, battery
    or heat moves). Maps: arguments (cook names or indices), default all of
    build/gen/map_pack.json. Screenshots: lo-<map>-<weapon>.png."""
    names = ['pistol', 'ar', 'sniper', 'rocket', 'needler', 'plasma', 'shotgun', 'ppistol', 'fuelrod', 'flamer']
    pack = [m['map'] for m in json.loads((GEN / 'map_pack.json').read_text())['maps']]
    maps = maps or pack
    s = Session()
    fails, rows = [], {}
    try:
        boot_to_menu(s, 'HALO')
        for m in maps:
            mi = map_index(m); key = pack[mi]; rows[key] = []
            for w in range(10):
                s.tap('A', after=0.6)                  # into the setup screen first: the menu restores setup on the way back
                set_loadout(s, w, 255, bots=0)         # isolate loadout/fire checks from enemy attacks
                s.g.write(s.sym['setup'] + 6, bytes([mi])); s.run(0.1)
                press_start(s)
                s.run(0.8)
                # a spawn on top of a pickup may add (or swap in) a second gun: use the slot holding w
                slots = list(s.g.read(s.sym['act'] + ACT_OFF['weapon'], 2))
                slot = slots.index(w) if w in slots else 0
                s.g.write(s.sym['act'] + ACT_OFF['cur'], bytes([slot])); s.run(0.5)
                held, cur = slots[slot], s.g.read(s.sym['act'] + ACT_OFF['cur'], 1)[0]
                rd = lambda: (struct.unpack('<2h', s.g.read(s.sym['act'] + ACT_OFF['mag'], 4))[slot], struct.unpack('<2h', s.g.read(s.sym['act'] + 66, 4))[slot])
                before = rd()
                s.keys([fire_key(s)]); s.run(0.3); mid = rd(); s.run(0.9); s.keys([]); s.run(0.4)   # mid: the fuel rod's heat
                s.shot('lo-%s-%s' % (key, names[w]))                                               # (unlimited rounds) recovers fast
                after = rd()
                if after == before and mid != before:
                    after = mid
                alive = s.g.read(s.sym['act'] + 34, 1)[0]
                ok = in_match(s) and held == w and cur == slot and (after != before or not alive)
                rows[key].append(dict(w=names[w], slots=slots, held=held, before=before, after=after, alive=alive, ok=ok))
                print('%-15s %-8s %s held=%d mag/heat %s -> %s%s' % (key, names[w], 'OK ' if ok else 'FAIL', held, before, after, '' if alive else ' (died)'))
                if not ok:
                    fails.append('%s/%s' % (key, names[w]))
                quit_match(s); s.run(0.4)
                for _ in range(3):                     # a missed pause chord leaves the match running: retry the quit
                    if not in_match(s):
                        break
                    s.run(0.5); quit_match(s); s.run(0.6)
    finally:
        s.close()
    (SHOTS / 'loadouttest.json').write_text(json.dumps(rows, indent=1))
    print('loadouttest %s' % ('OK' if not fails else 'FAIL: ' + ', '.join(fails)))
    return 1 if fails else 0


def weapontest():
    """Weapon fidelity from the tag cook (tuning_data.h): pistol rate cap
    (3.5 shots a second), assault rifle bloom up while firing and back down,
    plasma rifle x2 vs shields / x0.5 vs flesh, a front melee breaking a full
    shield (50-60 x1.4), needles homing onto an off-axis bot and the 7th one
    setting off the supercombine. Screenshots: wpn-*.png."""
    s = Session()
    cx, cy, cz = -4.21, -0.22, 11.9
    out, ok = {}, True

    def check(tag, cond, info):
        nonlocal ok
        out[tag] = dict(ok=bool(cond), **info); ok = ok and bool(cond)
        print('%-24s %s %s' % (tag, 'OK ' if cond else 'FAIL', info))
    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 0, 1)
        start_quick_battle(s)
        off = act_off(s)
        af = lambda k, n: actor_field(s, off, k, n)

        def bot_reset(d, side=0.0):
            s.g.write(s.sym['act'] + off['size'] + off['shield'], struct.pack('<2h', 100, 100))
            place(s, 1, cx + side, cy + 1.5, cz + d, 32768)
        place(s, 0, cx, cy + 0.4, cz, 0); place(s, 1, 40, 5, 40, 0, 1)
        s.run(1.0)
        # ---- pistol: mashing fire cannot beat the tag rate (3.5 a second)
        give_weapon(s, 0, 12); s.run(0.5)
        t0 = s.u32s('tick', 1)[0]
        for _ in range(25):
            s.tap('R', hold=0.07, after=0.07)
        ticks = s.u32s('tick', 1)[0] - t0
        shots = 12 - actor(s, 0)['mag']
        check('pistol-rate-cap', 4 <= shots <= ticks / 8.57 + 1, dict(shots=shots, presses=25, ticks=ticks, cap=round(ticks / 8.57 + 1, 1)))
        # ---- assault rifle: bloom climbs while firing, settles after
        give_weapon(s, 1, 60); s.run(0.5)
        s.keys(['R']); s.run(1.2)
        b_hi = af(0, 'bloom'); s.shot('wpn-ar-bloom')
        s.keys([]); s.run(1.5)
        b_lo = af(0, 'bloom')
        check('ar-bloom', b_hi >= 200 and b_lo == 0, dict(firing=b_hi, after=b_lo))
        # ---- plasma rifle: one bolt vs a full shield, one vs bare flesh
        give_weapon(s, 5, 1000); bot_reset(3.0); s.run(0.8)
        tick_tap(s, 'R', 1, after=0.4)
        sh = af(1, 'shield')
        s.g.write(s.sym['act'] + off['size'] + off['shield'], struct.pack('<h', 0))
        tick_tap(s, 'R', 1, after=0.4)
        hp = af(1, 'health')
        check('plasma-multipliers', 60 <= sh <= 70 and 88 <= hp <= 93, dict(shield_after_bolt=sh, health_after_bolt=hp, expect='66 / 91'))
        # ---- melee from the front: a full shield breaks, a little bleeds through
        place(s, 0, cx, cy + 0.4, cz, 49152)
        s.g.write(s.sym['act'] + off['size'] + off['shield'], struct.pack('<2h', 100, 100))
        place(s, 1, cx - 0.45, cy + 1.5, cz, 16384, 3); s.run(0.8)
        for _ in range(20):
            grounded=[s.g.read(s.sym['act']+k*off['size']+off['alive']+2,1)[0] for k in (0,1)]
            if all(grounded):break
            s.run(0.5)
        if not all(grounded):raise RuntimeError('Weapon melee fixture did not land: '+str([actor(s,k) for k in (0,1)]))
        tick_tap(s,'B',2,after=0.5)
        check('melee-breaks-shield', af(1, 'shield') == 0 and 94 <= af(1, 'health') < 100,
              dict(shield=af(1, 'shield'), health=af(1, 'health'), grounded_before=grounded, expect='0 / 97'))
        place(s, 0, cx, cy + 0.4, cz, 0)
        # ---- needler: aim 10 degrees off the bot; needles home in and the 7th supercombines
        s.run(3.0)                                                   # shield delay passes
        bot_reset(4.0); give_weapon(s, 4, 20); s.run(1.0)
        place(s, 0, cx, cy + 0.4, cz, 1800)
        s.keys(['R'])
        stuck_max, superfx, flight = 0, False, False
        for i in range(45):
            s.run(0.1)
            stuck_max = max(stuck_max, af(1, 'needles_stuck'))
            if not flight and i == 6:
                s.shot('wpn-needles-flight'); flight = True
            if 10 in fx_types(s):
                superfx = True; s.shot('wpn-supercombine'); s.keys([]); s.run(0.15); s.shot('wpn-supercombine-b'); break
        s.keys([])
        nf = s.g.read(s.sym['nfeed'], 1)[0]
        feed = s.g.read(s.sym['feed'], 32)
        lines = [tuple(feed[k * 8:k * 8 + 3]) for k in range(min(nf, 4))]
        check('needler-homing', stuck_max >= 3, dict(max_embedded=stuck_max))
        check('supercombine', superfx and any(v == 1 and ic == 4 for _, v, ic in lines), dict(fx=superfx, feed=lines))
        print('weapontest', 'OK' if ok else 'FAILED')
        (SHOTS / 'weapontest.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


DECAL_SLOTS = 30          # game.c MAX_DECALS + MAX_SCORCH (Decal: 12 bytes, kind at +9)


def decal_kinds(s):
    raw = s.g.read(s.sym['decals'], DECAL_SLOTS * 12)
    return [raw[i * 12 + 9] for i in range(DECAL_SLOTS) if raw[i * 12 + 9] != 255]


def set_pitch(s, k, pitch):
    s.g.write(s.sym['act'] + k * ACTOR_SIZE + 26, struct.pack('<h', pitch))


def decaltest():
    """Impact decals and debris (render-only): AR holes on a wall and the
    floor, plasma burns hot then cool, a frag scorch, the creek splash, and
    the frame-cost A/B with the decals drawn and hidden at one pose.
    Screenshots: decal-*.png."""
    s = Session()
    cx, cy, cz = -4.21, -0.22, 11.9
    out, ok = {}, True

    def check(tag, cond, info):
        nonlocal ok
        out[tag] = dict(ok=bool(cond), **info); ok = ok and bool(cond)
        print('%-22s %s %s' % (tag, 'OK ' if cond else 'FAIL', info))
    try:
        boot_to_menu(s, 'HALO'); set_loadout(s, 1, 5)
        start_quick_battle(s)
        place(s, 0, cx, cy + 0.4, cz, 16384); place(s, 1, 40, 5, 40, 0, 1)
        s.run(1.0)
        # ---- assault rifle into the wall (+x), then the floor
        s.keys(['R']); s.run(0.25); s.shot('decal-debris'); s.run(0.5); s.keys([]); s.run(0.3)
        wall = decal_kinds(s)
        s.shot('decal-ar-wall')
        check('ar-wall-decals', sum(1 for k in wall if k in (0, 1)) >= 3, dict(kinds=wall))
        place(s, 0, cx, cy + 0.4, cz, 0); s.run(0.2); set_pitch(s, 0, -5200)
        s.keys(['R']); s.run(0.6); s.keys([]); s.run(0.3)
        set_pitch(s, 0, -5200); s.run(0.1)
        fl = decal_kinds(s)
        s.shot('decal-ar-floor')
        check('ar-floor-decals', sum(1 for k in fl if k == 0) >= 3, dict(kinds=fl))
        # ---- plasma rifle into the wall: hot burns, cool after the glow lifetime
        set_pitch(s, 0, 0); place(s, 0, cx, cy + 0.4, cz, 16384)
        s.g.write(s.sym['act'] + ACT_OFF['cur'], bytes([1])); s.run(0.6)
        s.keys(['R']); s.run(0.3); s.keys([]); s.run(0.1)
        s.shot('decal-plasma-hot')
        pk = decal_kinds(s)
        s.run(2.5); s.shot('decal-plasma-cool')
        check('plasma-burns', 4 in pk, dict(kinds=pk))
        # ---- frame cost with ~30 decals in view: drawn vs hidden
        s.g.write(s.sym['act'] + ACT_OFF['cur'], bytes([0])); s.run(0.4)
        s.keys(['R']); s.run(0.8); s.keys([]); s.run(0.3)
        costs = {}
        for flag in (0, 1, 0, 1):
            s.u16('dbg_no_decals', flag); s.run(2.5)
            pr = s.profile()
            costs.setdefault(flag, []).append(pr['avg_frame'])
            out.setdefault('profile_%d' % flag, []).append({k: pr[k] for k in ('avg_frame', 'avg_sim', 'avg_xform', 'avg_raster', 'avg_bb', 'avg_tris', 'ticks', 'fps_x10')})
        s.u16('dbg_no_decals', 0)
        on, off = sum(costs[0]) / 2, sum(costs[1]) / 2
        pct = (on - off) * 100.0 / off if off else 0
        print(out.get('profile_0'), out.get('profile_1'))
        # budget: 3 % of a typical match frame (1M cycles, ~16.8 fps); this close wall view is a cheap frame, so its percent reads higher
        check('decal-cost', on - off <= 30000, dict(avg_frame_drawn=round(on), avg_frame_hidden=round(off), cycles=round(on - off),
                                             percent_of_this_frame=round(pct, 2), percent_of_1M=round((on - off) / 10000.0, 2),
                                             visible=len(decal_kinds(s))))
        # ---- frag grenade into the open: scorch on the floor
        s.g.write(s.sym['act'] + 51, bytes([2, 0]))
        place(s, 0, cx, cy + 0.4, cz, 0); s.run(0.4); set_pitch(s, 0, -3000)     # lob it short: it rests before the fuse ends
        tick_tap(s, 'L', 2, after=3.2)
        sk = decal_kinds(s)
        s.shot('decal-scorch')
        check('frag-scorch', 8 in sk, dict(kinds=sk))
        # ---- the creek: bullets into the water splash
        place(s, 0, 14.8, 1.0, 3.6, 0); s.run(0.8); set_pitch(s, 0, -4600)
        splashes = 0
        s.keys(['R'])
        for i in range(6):
            s.run(0.12); set_pitch(s, 0, -4600)
            splashes = max(splashes, sum(1 for t in fx_types(s) if t == 16 + 9))
            if i == 2:
                s.shot('decal-water')
        s.keys([])
        check('water-splash', splashes > 0, dict(splashes=splashes, water_box=list(struct.unpack('<5h', s.g.read(s.sym['water_box'], 10)))))
        print('decaltest', 'OK' if ok else 'FAILED')
        (SHOTS / 'decaltest.json').write_text(json.dumps(out, indent=2))
    finally:
        s.close()
    return 0 if ok else 1


def lobby():
    """System Link lobby (cable probe, wireless adapter probe), back out, then a
    solo match and the Controls page. Fails on a crash (no match running), a
    stack region under STACK_MIN_REGION, or less than STACK_MIN_FREE never used."""
    s = Session()
    try:
        title_past(s); s.shot('l1-main-menu')                                             # exact-tick taps below: GDB-timed taps were dropped
        tick_tap(s, 'DOWN', 2, after=0.4); s.shot('l2-main-system-link')
        tick_tap(s, 'A', 2, after=1.5); s.shot('l3-lobby')
        tick_tap(s, 'START', 2, after=0.5); s.shot('l4-lobby-start-refused')
        s.run(3.5); s.shot('l5-lobby-after-probe')
        tick_tap(s, 'B', 2, after=0.8); s.shot('l6-back-to-menu')
        tick_tap(s, 'UP', 2, after=0.4); tick_tap(s, 'A', 2, after=0.6); press_start(s); s.shot('l7-solo-after-lobby')
        s.autoplay(True); s.run(4.0); s.shot('l8-solo-autoplay')
        p = s.profile()
        running = s.u16('match_running') == 1
        s.autoplay(False)
        set_layout(s, 'CLASSIC')
        open_pause(s); s.tap('DOWN'); s.tap('DOWN'); s.tap('A', after=0.8); s.shot('l9-controls'); s.tap('B', after=0.4)
        st = stack_report(s)
        ok = running and st['region'] >= STACK_MIN_REGION and st['free_min'] >= STACK_MIN_FREE
        print(json.dumps(dict(ok=ok, match_running=running, fps=p['fps_x10'] / 10, link_isr=p['link_isr'], net=p['net'], stack=st), indent=1))
        return 0 if ok else 1
    finally:
        s.close()


def loopback(seconds):
    s = Session()
    try:
        boot_to_menu(s)
        s.u16('dbg_link_loop', 1); s.u16('dbg_link_loss', 2); s.u16('dbg_autoplay', 1)
        start_quick_battle(s)
        samples = []
        t = 0
        while t < seconds:
            s.run(2.0); t += 2
            p = s.profile()
            st = dict(checks=s.u32s('net_hash_checks', 1)[0], resends=s.u32s('net_resends', 1)[0],
                      lost=s.g.read(s.sym['net_sync_lost'], 1)[0], tick=s.u32s('tick', 1)[0])
            samples.append(dict(fps=p['fps_x10'] / 10, frame=p['avg_frame'], link_isr=p['link_isr'], net=p['net'], **st))
            print(samples[-1])
            if len(samples) % 3 == 0:
                s.shot('lb-%02d' % len(samples))
            if st['lost'] or not in_match(s):
                break
        out = dict(samples=samples, sync_lost=samples[-1]['lost'], hash_checks=samples[-1]['checks'],
                   resends=samples[-1]['resends'], net_cycles_avg=sum(x['net'] for x in samples) // len(samples))
        (SHOTS / 'loopback.json').write_text(json.dumps(out, indent=2))
        print(json.dumps({k: v for k, v in out.items() if k != 'samples'}, indent=2))
        if out['sync_lost'] or not out['hash_checks']:
            raise SystemExit('loopback lockstep FAILED')
    finally:
        s.close()


def determinism(ticks=900, selftest=False):
    """Record a match (autopilot input), replay it twice (pass 2 with uneven
    frame times), and require identical hash sequences. Then the same with a
    2-human lockstep match over the lossy loopback peer as the recording."""
    s = Session()
    results = {}
    try:
        boot_to_menu(s)
        s.u16('dbg_desync', 1 if selftest else 0)     # self-test: pass 2 must diverge from tick 450
        for name, loop in ((('solo', 0),) if selftest else (('solo', 0), ('loopback', 1))):
            s.u16('dbg_rec_ticks', ticks); s.u16('dbg_autoplay', 1)
            s.u16('dbg_link_loop', loop); s.u16('dbg_link_loss', 1 if loop else 0)
            s.u16('dbg_replay', 1)
            start_quick_battle(s)
            wait_match_end(s)
            s.u16('dbg_link_loop', 0)
            for _ in range(2):
                s.u16('dbg_replay', 2)
                start_quick_battle(s)
                wait_match_end(s)
            s.u16('dbg_replay', 0)
            r = rep_info(s)
            seqs = [s.u32s('rep_hash', r['nhash%d' % k], k * REP_HASHES * 4) for k in range(3)]
            ok = r['nhash0'] > 0 and seqs[0] == seqs[1] == seqs[2]
            first_bad = next((i for i, (a, b, c) in enumerate(zip(*seqs)) if not a == b == c), None)
            results[name] = dict(ok=ok, ticks=r['ticks'], humans=r['nhumans'], bots=r['bots'], hashes=[len(q) for q in seqs],
                                 first_mismatch=first_bad, sync_checks=r['sync_checks'], resends=r['resends'],
                                 head=['%08x' % h for h in seqs[0][:4]])
            print(name, json.dumps(results[name]))
            s.shot('det-%s' % name)
        if selftest:
            r = results['solo']
            if r['ok'] or r['first_mismatch'] != 450 // 30 - 1:
                raise SystemExit('determinism self-test FAILED: injected divergence not caught where expected')
            print('determinism self-test OK: injected divergence caught at hash', r['first_mismatch'])
            return
        (SHOTS / 'determinism.json').write_text(json.dumps(results, indent=2))
        if not all(v['ok'] for v in results.values()):
            raise SystemExit('determinism FAILED')
        print('determinism OK')
    finally:
        s.close()

# ---- vehicles (src/vehicle.h Vehicle, 68 bytes; game.c actor_veh/actor_seat)
VEH_SIZE = 68
PROJ_SIZE, MAX_PROJ = 32, 48
P_VBOLT, P_TBOLT, P_SHELL, P_VFUELROD = 10, 11, 12, 13
VEH_TYPES = ['warthog', 'ghost', 'scorpion', 'banshee', 'rwarthog', 'turret', 'warthog_mp', 'wraith']
# vehicle.c veh_info enter8 / seat8 (the model's '<seat> enter' and seat markers, Q8 x right, y up, z fwd)
_HOG_ENTER = [(-154, 0, -6), (0, 0, -304), (154, 0, -6)]
VEH_ENTER = dict(warthog=_HOG_ENTER, warthog_mp=_HOG_ENTER, rwarthog=_HOG_ENTER, ghost=[(0, 29, -19)],
                 scorpion=[(-300, 19, 8), (-324, 19, 69), (313, 19, 94), (-343, 19, -144), (346, 19, -124)],
                 banshee=[(0, 97, -278)], turret=[(0, 134, -15)])


def vehicle(s, i):
    raw = s.g.read(s.sym['veh'] + i * VEH_SIZE, VEH_SIZE)
    x, y, z, vx, vy, vz = struct.unpack('<6i', raw[0:24])
    yaw, pitch, roll, turret, speed, idle = struct.unpack('<H5h', raw[24:36])
    cooldown, cooldown2 = struct.unpack('<2h', raw[36:40])
    typ, alive, place_i = raw[48], raw[49], raw[51]
    seats = [b - 256 if b > 127 else b for b in raw[55:60]]
    upend, turn = raw[61], struct.unpack('<h', raw[64:66])[0]
    return dict(x=x / 4096, y=y / 4096, z=z / 4096, speed=(abs(vx) + abs(vz)) / 4096, vy=vy / 4096, yaw=yaw, pitch=pitch, roll=roll, upend=upend, turn=turn,
                turret=turret, idle=idle, place=place_i, cooldown=cooldown, cooldown2=cooldown2, loaded=raw[53], type=VEH_TYPES[typ] if typ < len(VEH_TYPES) else typ, alive=alive, seats=seats)


def proj_types(s):
    raw = s.g.read(s.sym['proj'], PROJ_SIZE * MAX_PROJ)
    return [raw[i * PROJ_SIZE + 24] for i in range(MAX_PROJ)]


def set_vehicle_options(s, red, blue, counts=None, resp=0):
    """MatchSetup.veh (engine.h): vset[2] at +9, vcount[2][6] at +11, vresp at +23
    (after Build 1's suicide_penalty +7 and ladders +8)."""
    base = s.sym['setup']
    c = counts or [[0] * 6, [0] * 6]
    s.g.write(base + 9, bytes([red, blue] + c[0] + c[1] + [resp]))


def vehicle_count(s):
    return struct.unpack('<i', s.g.read(s.sym['nveh'], 4))[0]


def invalidate_vehicle_pair_cache(s):
    """Debugger-only pose/type writes bypass production pose-writer hooks."""
    if 'veh_pair_clear' in s.sym:
        s.g.write(s.sym['veh_pair_clear'],bytes(64))  # VEH_MAX=32: 496 pair bits, padded to 16 words


def set_vehicle_pos(s, i, x, z, yaw=None):
    """Harness only (solo, not lockstep): move vehicle i (units); it settles on the floor."""
    base = s.sym['veh'] + i * VEH_SIZE
    s.g.write(base, struct.pack('<i', int(x * 4096)))
    s.g.write(base + 8, struct.pack('<i', int(z * 4096)))
    s.g.write(base + 12, struct.pack('<3i', 0, 0, 0))
    if yaw is not None:
        s.g.write(base + 24, struct.pack('<H', yaw))
    invalidate_vehicle_pair_cache(s)


def actor_full(s, k):
    raw = s.g.read(s.sym['act'] + k * ACTOR_SIZE, 84)
    x, y, z = struct.unpack('<3i', raw[0:12])
    yaw, = struct.unpack('<H', raw[24:26])
    shield, health = struct.unpack('<2h', raw[28:32])
    kills, deaths = struct.unpack('<2h', raw[78:82])
    return dict(x=x / 4096, y=y / 4096, z=z / 4096, yaw=yaw, shield=shield, health=health, alive=raw[34], kills=kills, deaths=deaths)


def riding(s, k=0):
    v = s.g.read(s.sym['actor_veh'] + k, 1)[0]
    return -1 if v > 127 else v


def veh_cost(s):
    return s.u32s('dbg_veh_cyc', 3)


def vehicle_local8(s,v,local):
    """Match veh_local_pos, including hull pitch/roll and the ROM's Q14 trig."""
    if not hasattr(s,'vehicle_trig'):
        s.vehicle_trig=struct.unpack('<1024h',s.g.read(s.sym['sin_lut'],2048))
    sin=lambda a:s.vehicle_trig[(a&65535)>>6]
    sy,cy=sin(v['yaw']),sin(v['yaw']+16384)
    sp,cp=sin(v['pitch']),sin(v['pitch']+16384)
    sr,cr=sin(v['roll']),sin(v['roll']+16384)
    X=(cy*cr>>14,-sr,-sy*cr>>14);Y=(cy*sr>>14,cr,-sy*sr>>14)
    Z=((sy*cp+Y[0]*sp)>>14,Y[1]*sp>>14,(cy*cp+Y[2]*sp)>>14)
    Y=((Y[0]*cp-sy*sp)>>14,Y[1]*cp>>14,(Y[2]*cp-cy*sp)>>14)
    origin=[int(v[k]*4096)>>4 for k in ('x','y','z')]
    return [(origin[k]+((local[0]*X[k]+local[1]*Y[k]+local[2]*Z[k])>>14))/256 for k in range(3)]


def board(s, i, seat=0, side=None):
    """Walk-free boarding: drop the player at the seat's entry point (vehicle.c enter8, the
    CE entry test is 1.0 wu from it or the seat marker), then START tap (HALO: use); up to 3 tries."""
    attempts=[]
    for _ in range(3):
        v = vehicle(s, i)
        if not v['alive']:return -1
        if not actor_full(s,0)['alive']:
            unplace(s,0)
            for _ in range(30):
                s.run(0.5)
                if actor_full(s,0)['alive']:break
            else:raise RuntimeError('Boarding fixture: player did not respawn')
        px,py,pz=vehicle_local8(s,v,VEH_ENTER[v['type']][seat])
        place(s, 0, px, py + 0.3, pz, v['yaw'], 3); s.run(0.6); unplace(s, 0); s.run(0.4)
        tick_tap(s, 'START', 2, after=0.6)
        actual=s.g.read(s.sym['actor_seat'],1)[0]
        attempts.append(dict(vehicle=riding(s),seat=actual,actor=actor_full(s,0),target=vehicle(s,i)))
        if riding(s) == i and actual==seat:return i
    print('board failed',json.dumps(dict(target=i,seat=seat,attempts=attempts)),flush=True)
    return -1


def vehicletest():
    """Blood Gulch (HCE_MAP, default bloodgulch): look at each vehicle, board the
    Warthog, drive, splatter the bot, leave; Ghost: drive and shoot; Scorpion:
    destroy the empty Warthog with the cannon and wait for nothing else to
    break. Mesh cost from dbg_veh_cyc. Exit code 0 when every step passed."""
    os.environ.setdefault('HCE_MAP', 'bloodgulch')
    s = Session()
    res = {}
    try:
        boot_to_menu(s, 'HALO')
        set_loadout(s, 1, 0, bots=1)
        start_quick_battle(s)
        s.run(1.0)
        n = vehicle_count(s)
        vs = [vehicle(s, i) for i in range(n)]
        res['vehicles'] = [(v['type'], round(v['x'], 1), round(v['y'], 1), round(v['z'], 1)) for v in vs]
        place(s, 1, vs[0]['x'] + 30, vs[0]['y'] + 2, vs[0]['z'] + 30, 0, 3)      # park the bot out of the way
        BOT_HOLD['pos'] = (vs[0]['x'] + 30, vs[0]['y'] + 2, vs[0]['z'] + 30)
        import math
        # 1. every type from outside, 4 units off its nose-left quarter
        seen = set()
        for i, v in enumerate(vs):
            if v['type'] in seen:
                continue
            seen.add(v['type'])
            a = v['yaw'] / 65536 * 2 * math.pi + 0.8
            d = 4.5 if v['type'] != 'scorpion' else 7.0
            px, pz = v['x'] + math.sin(a) * d, v['z'] + math.cos(a) * d
            place(s, 0, px, v['y'] + 1.5, pz, yaw_to(px, pz, v['x'], v['z']), 3)
            c0 = veh_cost(s); s.run(1.2); c1 = veh_cost(s)
            fr = max(1, c1[2] - c0[2])
            res['look_' + v['type']] = dict(xform_bin_cycles=(c1[0] - c0[0]) // fr, raster_cycles=(c1[1] - c0[1]) // fr, fps=s.profile()['fps_x10'] / 10)
            s.shot('v1-look-%s' % v['type'])
        unplace(s, 0); s.run(0.3)
        # 2. board the Warthog and drive
        wi = next(i for i, v in enumerate(vs) if v['type'] in ('warthog', 'warthog_mp'))
        r = board(s, wi)
        res['enter_warthog'] = r == wi
        s.run(0.3)
        res['vm_hidden_chase'] = vm_drawn(s) == 0
        s.shot('v2-warthog-seated')
        w0 = vehicle(s, wi)
        c0 = veh_cost(s)
        s.hold(['UP'], 3.0)
        w1 = vehicle(s, wi)
        c1 = veh_cost(s)
        fr = max(1, c1[2] - c0[2])
        res['drive'] = dict(moved=round(math.hypot(w1['x'] - w0['x'], w1['z'] - w0['z']), 2), speed=round(w1['speed'], 3),
                            pitch=w1['pitch'], roll=w1['roll'], fps=s.profile()['fps_x10'] / 10,
                            xform_bin_cycles=(c1[0] - c0[0]) // fr, raster_cycles=(c1[1] - c0[1]) // fr)
        s.shot('v3-warthog-driving')
        s.hold(['UP', 'RIGHT'], 1.2); s.shot('v4-warthog-turning')
        # 3. splatter, deterministic: stop, aim along the hull (no steering), hold the bot
        #    on the floor (place mode 1) 6 units ahead of the hood, drive straight at it
        s.keys([]); s.run(2.0)
        w2 = vehicle(s, wi)
        s.g.write(s.sym['act'] + 24, struct.pack('<H', w2['yaw']))   # the driver's aim = the hull's heading
        a = w2['yaw'] / 65536 * 2 * math.pi
        bx, bz = w2['x'] + math.sin(a) * 6, w2['z'] + math.cos(a) * 6
        b0 = actor_full(s, 1)
        place(s, 1, bx, w2['y'] + 0.02, bz, 0, 1)
        s.run(0.3)
        s.keys(['UP'])
        killed = False
        for _ in range(16):
            s.run(0.25)
            b = actor_full(s, 1)
            if b['deaths'] > b0['deaths']:
                killed = True
                break
        s.keys([])
        s.shot('v5-splatter')
        unplace(s, 1)
        res['splatter'] = dict(killed=killed, kills_player=actor_full(s, 0)['kills'])
        s.run(1.0)
        # 4. leave
        tick_tap(s, 'START', 2, after=0.6)
        res['exit_warthog'] = riding(s) == -1
        s.run(0.3)
        res['vm_back_on_foot'] = vm_drawn(s) == 1
        s.shot('v6-exit')
        # 5. Ghost: board, drive, fire bolts
        gi = next(i for i, v in enumerate(vs) if v['type'] == 'ghost')
        res['enter_ghost'] = board(s, gi) == gi
        g0 = vehicle(s, gi)
        s.hold(['UP'], 2.0)
        g1 = vehicle(s, gi)
        res['ghost_drive'] = dict(moved=round(math.hypot(g1['x'] - g0['x'], g1['z'] - g0['z']), 2), hover=round(g1['y'], 2))
        s.keys(['R']); s.run(0.3); s.shot('v7-ghost-fire'); s.run(0.7); s.keys([])
        tick_tap(s, 'START', 2, after=0.6)
        res['exit_ghost'] = riding(s) == -1
        # 6. Scorpion: put the (empty) Warthog 8 units ahead and shell it: it must stay (no body vitality)
        si = next(i for i, v in enumerate(vs) if v['type'] == 'scorpion')
        res["enter_scorpion"] = board(s, si) == si
        sc = vehicle(s, si)
        a = actor_full(s, 0)['yaw'] / 65536 * 2 * math.pi
        set_vehicle_pos(s, wi, sc['x'] + math.sin(a) * 8, sc['z'] + math.cos(a) * 8)
        s.run(0.8); s.shot('v8-scorpion-aim')
        shells = 0
        for k in range(3):
            tick_tap(s, 'R', 2, after=0.1)
            # fired: the cannon chambers (cooldown set to 4 s); the shell itself may already
            # have hit the Warthog 8 units ahead (3.33 wu/tick) before this read
            if riding(s) == si and (P_SHELL in proj_types(s) or vehicle(s, si)['cooldown'] > 0):
                shells += 1
            if k == 0:
                s.shot('v9-scorpion-fire')
            s.run(4.2)                                    # the cannon chambers every round: 4 s
        s.run(0.3); s.shot('v10-warthog-shelled')
        wd = vehicle(s, wi)
        res['shell'] = dict(shells_seen=shells, warthog_alive=wd['alive'])
        tick_tap(s, 'START', 2, after=0.6)
        s.run(2.0)
        # seated riders from outside: the bot in every seat of each type here
        res['riders'] = {}
        for t in ('warthog', 'ghost', 'scorpion'):
            ti = next(i for i, v in enumerate(vs) if v['type'] == t)
            res['riders'][t] = [rider_shot(s, ti, t, st, 'v11') for st in RIDER_SEATS[t]]
        res['still_running'] = in_match(s)
        res['fps_end'] = s.profile()['fps_x10'] / 10
        ok = all([res['enter_warthog'], res['drive']['moved'] > 3, res['splatter']['killed'], res['exit_warthog'],
                  res['enter_ghost'], res['ghost_drive']['moved'] > 1, res['exit_ghost'], res['enter_scorpion'],
                  res['shell']['shells_seen'] >= 2, res['shell']['warthog_alive'], res['still_running'],
                  res['vm_hidden_chase'], res['vm_back_on_foot'], all(all(x) for x in res['riders'].values())])
        res['ok'] = ok
        print(json.dumps(res, indent=1))
        (SHOTS / 'vehicletest.json').write_text(json.dumps(res, indent=2))
        return 0 if ok else 1
    finally:
        s.close()


def bansheetest():
    """Banshee map (HCE_MAP, default gephyrophobia): board, fly (throttle, climb by
    aiming up), fire both triggers (bolts: R, fuel rod: L), exit."""
    import math
    os.environ.setdefault('HCE_MAP', 'gephyrophobia')
    s = Session()
    res = {}
    try:
        boot_to_menu(s, 'HALO')
        set_loadout(s, 1, 0, bots=1)
        start_quick_battle(s)
        s.run(1.0)
        n = vehicle_count(s)
        vs = [vehicle(s, i) for i in range(n)]
        res['vehicles'] = [v['type'] for v in vs]
        place(s, 1, vs[0]['x'] + 40, vs[0]['y'] + 2, vs[0]['z'] + 40, 0, 3)
        bi = next(i for i, v in enumerate(vs) if v['type'] == 'banshee')
        v = vs[bi]
        a = v['yaw'] / 65536 * 2 * math.pi + 0.8
        px, pz = v['x'] + math.sin(a) * 4.5, v['z'] + math.cos(a) * 4.5
        place(s, 0, px, v['y'] + 1.5, pz, yaw_to(px, pz, v['x'], v['z']), 3)
        c0 = veh_cost(s); s.run(1.2); c1 = veh_cost(s)
        fr = max(1, c1[2] - c0[2])
        res['look'] = dict(xform_bin_cycles=(c1[0] - c0[0]) // fr, raster_cycles=(c1[1] - c0[1]) // fr, fps=s.profile()['fps_x10'] / 10)
        s.shot('b1-look-banshee')
        unplace(s, 0); s.run(0.3)
        res['enter'] = board(s, bi) == bi
        s.shot('b2-seated')
        b0 = vehicle(s, bi)
        s.keys(['UP']); s.run(1.5)
        s.g.write(s.sym['act'] + 26, struct.pack('<h', 4000))     # aim up (pitch): the nose follows
        s.run(2.0)
        b1 = vehicle(s, bi)
        s.shot('b3-flying')
        res['fly'] = dict(moved=round(math.hypot(b1['x'] - b0['x'], b1['z'] - b0['z']), 2), climbed=round(b1['y'] - b0['y'], 2),
                          pitch=b1['pitch'], roll=b1['roll'], fps=s.profile()['fps_x10'] / 10)
        s.g.write(s.sym['act'] + 26, struct.pack('<h', 0))
        s.keys(['UP', 'RIGHT']); s.run(1.0); s.shot('b4-banking')
        res['bank_roll'] = vehicle(s, bi)['roll']
        s.keys(['R']); s.run(0.25)
        bolts = proj_types(s).count(P_VBOLT)
        s.shot('b5-bolts'); s.run(0.5); s.keys([])
        tick_tap(s, 'L', 2, after=0.15)
        rods = proj_types(s).count(P_VFUELROD)
        s.shot('b6-fuelrod'); s.run(1.5); s.shot('b7-fuelrod-blast')
        res['fire'] = dict(bolts=bolts, fuel_rods=rods)
        s.keys([]); s.run(2.0)                            # throttle off: it slows and hovers
        tick_tap(s, 'START', 2, after=1.0)
        res['exit'] = riding(s) == -1
        s.run(1.5); s.shot('b8-exit')
        res['banshee_after_exit'] = vehicle(s, bi)
        res['still_running'] = in_match(s)
        ok = all([res['enter'], res['fly']['moved'] > 2, res['fly']['climbed'] > 0.3, bolts > 0, rods > 0, res['exit'], res['still_running']])
        res['ok'] = ok
        print(json.dumps(res, indent=1))
        (SHOTS / 'bansheetest.json').write_text(json.dumps(res, indent=2))
        return 0 if ok else 1
    finally:
        s.close()


def wraithshots():
    """Wraith preview (VT_WRAITH, merge-build2 step 1b): on Blood Gulch (HCE_MAP), retype the first Scorpion
    placement's vehicle to the Wraith, let it settle, and photograph it with the GBA renderer from a 3/4
    front view at 5 units, the side at 5 units and far away (far mesh LOD, beyond the 8-unit switch).
    Shots: wraith-34front, wraith-side, wraith-far (+ '-clean' without the OBJ layer)."""
    import math
    os.environ.setdefault('HCE_MAP', 'bloodgulch')
    s = Session()
    res = {}
    try:
        boot_to_menu(s, 'HALO')
        set_loadout(s, 1, 0, bots=1)
        start_quick_battle(s)
        s.run(1.0)
        n = vehicle_count(s)
        vs = [vehicle(s, i) for i in range(n)]
        res['vehicles'] = [v['type'] for v in vs]
        wi = next(i for i, v in enumerate(vs) if v['type'] == 'scorpion')
        s.g.write(s.sym['veh'] + wi * VEH_SIZE + 48, bytes([VEH_TYPES.index('wraith')]))   # Vehicle.type
        invalidate_vehicle_pair_cache(s)
        place(s, 1, vs[0]['x'] + 40, vs[0]['y'] + 2, vs[0]['z'] + 40, 0, 3)                # the bot, out of the way
        s.run(2.0)
        v = vehicle(s, wi)
        res['wraith'] = v
        views = [('34front', math.pi / 4, 5.0), ('side', math.pi / 2, 5.0), ('far', math.pi / 4, 14.0)]
        res['views'] = {}
        for tag, da, dist in views:
            a = v['yaw'] / 65536 * 2 * math.pi + da
            px, pz = v['x'] + math.sin(a) * dist, v['z'] + math.cos(a) * dist
            place(s, 0, px, v['y'] + 1.5, pz, yaw_to(px, pz, v['x'], v['z']), 3)
            s.run(1.0)
            c0 = veh_cost(s); s.run(1.2); c1 = veh_cost(s)
            fr = max(1, c1[2] - c0[2])
            res['views'][tag] = dict(dist=dist, angle_deg=round(math.degrees(da)), frames_with_vehicles=c1[2] - c0[2],
                                     xform_bin_cycles=(c1[0] - c0[0]) // fr, raster_cycles=(c1[1] - c0[1]) // fr,
                                     fps=s.profile()['fps_x10'] / 10)
            s.shot('wraith-' + tag)
            s.shot('wraith-%s-clean' % tag, objs=False)
        res['type_after'] = vehicle(s, wi)['type']
        res['still_running'] = in_match(s)
        ok = res['type_after'] == 'wraith' and res['still_running'] and all(x['frames_with_vehicles'] > 0 for x in res['views'].values())
        res['ok'] = ok
        print(json.dumps(res, indent=1))
        (SHOTS / 'wraithshots.json').write_text(json.dumps(res, indent=2))
        return 0 if ok else 1
    finally:
        s.close()


def vehwatch():
    os.environ.setdefault('HCE_MAP', 'bloodgulch')
    s = Session()
    try:
        boot_to_menu(s, 'HALO')
        set_loadout(s, 1, 0, bots=1)
        start_quick_battle(s)
        for k in range(16):
            s.run(0.5)
            n = vehicle_count(s)
            print(k, [(v['type'][:2], round(v['x'], 1), round(v['y'], 2), round(v['z'], 1), v['alive'], round(v['vy'], 3)) for v in (vehicle(s, i) for i in range(n))], flush=True)
    finally:
        s.close()


def vehspawn():
    """Vehicle options: DEFAULT, NONE, WARTHOGS (only warthogs), CUSTOM 1 ghost per
    team (HCE_MAP, default bloodgulch). One fresh boot per setting."""
    os.environ.setdefault('HCE_MAP', 'bloodgulch')
    cases = [('default', 0, 0, None), ('none', 1, 1, None), ('warthogs', 2, 2, None),
             ('custom_1_ghost', 8, 8, [[0, 1, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0]])]
    res = {}
    for name, red, blue, counts in cases:
        s = Session()
        try:
            boot_to_menu(s, 'HALO')
            set_loadout(s, 1, 0, bots=1)
            set_vehicle_options(s, red, blue, counts)
            start_quick_battle(s)
            s.run(1.0)
            n = vehicle_count(s)
            res[name] = sorted(vehicle(s, i)['type'] for i in range(n))
            s.shot('s-%s' % name)
        finally:
            s.close()
    ok = (len(res['default']) > 0 and res['none'] == [] and len(res['warthogs']) > 0 and set(res['warthogs']) <= {'warthog', 'warthog_mp'}
          and set(res['custom_1_ghost']) <= {'ghost'} and 1 <= len(res['custom_1_ghost']) <= 2)
    res['ok'] = ok
    print(json.dumps(res, indent=1))
    (SHOTS / 'vehspawn.json').write_text(json.dumps(res, indent=2))
    return 0 if ok else 1



# ---- round 3: every vehicle map, every type (build/gen/vehicle_places.json from tools/cook_vehicles.py)
VCLASS = [0, 1, 2, 3, 4, 5, 0]                 # vehicle.c vclass: mp_warthog counts as a Warthog
VSET_TYPE = [0, 1, 2, 4, 3, 5]                 # vehicle.c vset_type: WARTHOG, GHOST, SCORPION, ROCKET WARTHOG, BANSHEE, GUN TURRET
VSET_NAMES = ['default', 'none', 'warthogs', 'ghosts', 'scorpions', 'rwarthogs', 'banshees', 'turrets', 'custom']
VEH_MAX = 32
RIDER_SEATS = dict(warthog=(0, 1, 2), warthog_mp=(0, 1, 2), rwarthog=(0, 1, 2), scorpion=(0, 1), ghost=(0,), banshee=(0,), turret=(0,))


def session_wait(tries=120):
    """A new Session, waiting for the shared GDB port (another lane's harness also uses it):
    multi-boot modes must not restart from scratch when one boot loses the race."""
    for k in range(tries):
        try:
            return Session()
        except (SystemExit, OSError, TimeoutError, ConnectionError):
            time.sleep(15)
    raise SystemExit('mgba_harness: GDB port never came free')


BOT_HOLD = {}                                       # where the harness holds the bot between rider shots


def seat_actor(s, k, i, seat):
    """Harness (game.c dbg_seat): seat actor k in vehicle i's seat; seat 7: leave."""
    s.g.write(s.sym['dbg_seat'], struct.pack('<H', 0x8000 | (k << 8) | (i << 3) | seat))
    # Frequent GDB stops can starve a costly frame under mGBA's audio/frame
    # throttling. Let it run continuously for half a second between polls.
    for _ in range(20):
        s.run(0.5)
        if s.u16('dbg_seat') == 0:
            return
    raise RuntimeError('Seat request was not consumed within 10 seconds; profile='+json.dumps(s.profile()))


def vm_drawn(s):
    return s.u16('dbg_vm_drawn')


def rider_shot(s, i, vtype, seat, tag):
    """The bot (actor 1) seated in vehicle i's seat, seen from outside (4.5 wu off the nose-left;
    the Scorpion 7): its seated sprite. Returns 1 when it sat (its actor_veh is i)."""
    import math
    unplace(s, 1)
    off=act_off(s);base=s.sym['act']+off['size'];bot_flag=base+off['alive']+1
    previous=s.g.read(bot_flag,1)
    # This is a stationary seated-art fixture. An active bot immediately drives
    # away during the screenshot, so later entry tests chase a moving vehicle.
    # Use its neutral command slot and align aim to the hull before seating.
    s.g.write(bot_flag,b'\x00')
    try:
        # During map startup the bot may already have boarded another vehicle.
        # Disable its thinking before leaving that seat and requesting this one.
        if riding(s,1)>=0:seat_actor(s,1,0,7)
        if not actor_full(s,1)['alive']:
            for _ in range(30):
                s.run(0.5)
                if actor_full(s,1)['alive']:break
            else:raise RuntimeError('Rider fixture: actor did not respawn')
            alive=actor_full(s,1)
            BOT_HOLD['pos']=(alive['x'],alive['y']+0.5,alive['z'])
        v=vehicle(s,i)
        s.g.write(base+24,struct.pack('<Hh',v['yaw'],-2731 if vtype=='banshee' else v['pitch']))
        seat_actor(s, 1, i, seat)
        sat = riding(s, 1) == i and s.g.read(s.sym['actor_seat']+1,1)[0]==seat
        if not sat:
            print('rider fixture failed',json.dumps(dict(actor=actor_full(s,1),riding=riding(s,1),requested_vehicle=i,requested_seat=seat,
                actual_seat=s.g.read(s.sym['actor_seat']+1,1)[0],vehicle=vehicle(s,i))),flush=True)
        v = vehicle(s, i)
        a = v['yaw'] / 65536 * 2 * math.pi + 0.8
        d = 7.0 if vtype == 'scorpion' else 4.5
        px, pz = v['x'] + math.sin(a) * d, v['z'] + math.cos(a) * d
        place(s, 0, px, v['y'] + 1.5, pz, yaw_to(px, pz, v['x'], v['z']), 3)
        s.run(0.8)
        s.shot('%s-%s-rider-seat%d' % (tag, vtype, seat))
        unplace(s, 0)
        seat_actor(s, 1, 0, 7)
    finally:s.g.write(bot_flag,previous)
    # hold the bot again where it was held before (its spawn): beside the vehicle it would
    # take the seat back once its re-entry wait is over
    hx, hy, hz = BOT_HOLD.get('pos') or (lambda b: (b['x'], b['y'] + 0.5, b['z']))(actor_full(s, 1))
    place(s, 1, hx, hy, hz, 0, 3)
    s.run(0.3)
    return int(sat)


def expected_spawns(m, types, red, blue, counts, gt=0):
    """The placements vehicle.c veh_spawn_allowed spawns (independent restatement; slayer = 0)."""
    out, placed = [], {}
    for i, p in enumerate(m['places']):
        side = 1 if p['team'] == 1 else 0
        st = (red, blue)[side]
        d = a = 1
        if m['flagged']:
            d, a = (p['flags'] >> gt) & 1, (p['flags'] >> (8 + gt)) & 1
        c = VCLASS[types.index(p['type'])]
        if st == 0:
            ok = d
        elif st == 1 or not a:
            ok = 0
        elif st == 8:
            k = VSET_TYPE.index(c)
            ok = placed.get((side, c), 0) < counts[side][k]
            if ok:
                placed[(side, c)] = placed.get((side, c), 0) + 1
        else:
            ok = VSET_TYPE[st - 2] == c
        if ok and len(out) < VEH_MAX:
            out.append(i)
    return out


def veh_try(s, i, vtype):
    """Board vehicle i, drive (turret: aim) and fire its weapon, leave."""
    import math
    s.poll_quantum=0.5
    r = {}
    gun_seat = 1 if vtype in ('warthog', 'warthog_mp', 'rwarthog') else 0
    v = vehicle(s, i)                              # in-game look from outside, 4.5 wu off its nose-left
    a = v['yaw'] / 65536 * 2 * math.pi + 0.8
    d = 7.0 if vtype == 'scorpion' else 4.5
    px, pz = v['x'] + math.sin(a) * d, v['z'] + math.cos(a) * d
    place(s, 0, px, v['y'] + 1.5, pz, yaw_to(px, pz, v['x'], v['z']), 3)
    c0 = veh_cost(s); s.run(1.2); c1 = veh_cost(s)
    fr = max(1, c1[2] - c0[2])
    r['look'] = dict(xform_bin_cycles=(c1[0] - c0[0]) // fr, raster_cycles=(c1[1] - c0[1]) // fr, fps=s.profile()['fps_x10'] / 10)
    s.shot('vm-%s-look' % vtype)
    unplace(s, 0); s.run(0.3)
    r['riders'] = [rider_shot(s, i, vtype, st, 'vm') for st in RIDER_SEATS.get(vtype, (0,))]
    r['vm_on_foot'] = vm_drawn(s)
    r['enter'] = board(s, i, 0) == i
    if not r['enter']:
        r['ok'] = False
        return r
    for _ in range(20):
        s.run(0.5)
        if vm_drawn(s)==0:break
    r['vm_hidden_seated'] = vm_drawn(s) == 0             # third-person seat: no viewmodel / hands
    s.shot('vm-%s-seated' % vtype)
    v0 = vehicle(s, i)
    if vtype == 'turret':
        y0 = v0['turret']
        s.g.write(s.sym['act'] + 24, struct.pack('<H', (actor_full(s, 0)['yaw'] + 8192) & 0xFFFF))   # aim 45 deg right
        s.run(0.8)
        r['aim'] = (vehicle(s, i)['turret'] - y0) & 0xFFFF
        r['drive_or_aim'] = r['aim'] != 0
    else:
        peak = 0.0
        for keys in (['UP'], ['DOWN']):            # forward; if a wall stops it at once, reverse
            s.keys(keys)
            t0 = s.u32s('tick', 1)[0]
            while s.u32s('tick', 1)[0] - t0 < 60:  # 2 s of sim time (30 Hz ticks), whatever the frame rate
                s.run(0.2)
                current=vehicle(s,i)
                peak = max(peak, current['speed'])
                # The test needs proof of driving, then a stationary gun-seat
                # check. Continuing after that proof can drive a valid source
                # placement straight off a nearby bridge or cliff.
                if math.hypot(current['x']-v0['x'],current['z']-v0['z'])>1.2 or not current['alive']:break
            s.keys([])
            v1 = vehicle(s, i)
            r['moved'] = round(math.hypot(v1['x'] - v0['x'], v1['z'] - v0['z']), 2)
            if r['moved'] > 1.0 or vtype != 'scorpion' and peak > 0.05:
                break
        r['peak_speed'] = round(peak, 3)
        r['drive_or_aim'] = r['moved'] > 1.0 or peak > 0.05
        s.shot('vm-%s-driving' % vtype)
        s.keys([])
        s.run(1.5)
    if gun_seat != 0:                              # the Warthogs' gun is the gunner's: leave, board the gunner seat
        tick_tap(s, 'START', 2, after=0.8)
        r['enter_gunner'] = board(s, i, gun_seat) == i
    if vtype == 'scorpion':
        r['seat'] = s.g.read(s.sym['actor_seat'], 1)[0]
        fired = False
        for _ in range(3):                         # the cannon fires on the press edge; retry a missed tap
            tick_tap(s, 'R', 2, after=0.1)
            for _ in range(8):                     # at 3-5 FPS the shot can land a few frames after the tap
                fired = vehicle(s, i)['cooldown'] > 0 or P_SHELL in proj_types(s)
                if fired:
                    break
                s.run(0.2)
            if fired:
                break
    else:
        r['seat'] = s.g.read(s.sym['actor_seat'], 1)[0]
        s.keys(['R'])
        fired = False
        fire_start=s.u32s('tick',1)[0]
        for _ in range(30):
            s.run(0.5)
            v2 = vehicle(s, i)
            fired = fired or v2['cooldown'] > 0 or v2['loaded'] > 0 or any(t in proj_types(s) for t in (P_VBOLT, P_TBOLT, 1))
            if s.u32s('tick',1)[0]-fire_start>=12:break
        r['held_fire_ticks']=s.u32s('tick',1)[0]-fire_start
        fired = fired and r['held_fire_ticks']>=12
        s.shot('vm-%s-fire' % vtype)
        s.keys([])
        s.run(0.3)
    if vtype == 'banshee':
        tick_tap(s, 'L', 2, after=0.15)
        r['fuel_rod'] = vehicle(s, i)['cooldown2'] > 0 or P_VFUELROD in proj_types(s)
        fired = fired and r['fuel_rod']
    r['fire'] = bool(fired and riding(s)==i and r['seat']==gun_seat)
    if not r['fire']:
        r['fire_failure']=dict(actor=actor_full(s,0),riding=riding(s),vehicle=vehicle(s,i),
            actual_seat=s.g.read(s.sym['actor_seat'],1)[0],command=s.u32s('cmd_words',1)[0],held=s.u16('key_held'))
    tick_tap(s, 'START', 2, after=0.8)
    r['exit'] = riding(s) == -1
    for _ in range(20):
        s.run(0.5)
        if vm_drawn(s)==1:break
    r['vm_back'] = vm_drawn(s) == 1                       # restored on exit
    r['ok'] = all([r['enter'], r['drive_or_aim'], r.get('enter_gunner', True), r['fire'], r['exit'],
                   r['vm_hidden_seated'], r['vm_back'], all(r['riders'])])
    return r


def vehmaps():
    """Every vehicle map (HCE_MAPS, default the 8 vehicle maps): for DEFAULT, NONE, each single
    type the map places and CUSTOM (4 of each per team), the spawned placements must equal the
    expected ones (the spawn rules restated here); then in the CUSTOM match board, drive (turret:
    aim) and fire every vehicle type the map has, and leave. One fresh boot per setting."""
    maps = (os.environ.get('HCE_MAPS') or 'bloodgulch sidewinder dangercanyon icefields timberland gephyrophobia infinity deathisland').split()
    vp = json.loads((GEN / 'vehicle_places.json').read_text())
    types = vp['types']
    allres = {}
    for name in maps:
        m = vp['maps'][name]
        classes = sorted({VCLASS[types.index(p['type'])] for p in m['places']})
        cases = [('default', 0, 0, None), ('none', 1, 1, None)]
        cases += [(VSET_NAMES[2 + VSET_TYPE.index(c)], 2 + VSET_TYPE.index(c), 2 + VSET_TYPE.index(c), None) for c in classes]
        cases += [('custom', 8, 8, [[4] * 6, [4] * 6])]
        res = dict(placements=len(m['places']), source=m['source'], by_type={}, settings={}, types={})
        for p in m['places']:
            res['by_type'][p['type']] = res['by_type'].get(p['type'], 0) + 1
        os.environ['HCE_MAP'] = name
        prev = SHOTS / ('vehmaps-%s.json' % name)
        if os.environ.get('HCE_RESUME') and prev.is_file() and json.loads(prev.read_text()).get('ok') is not None:
            allres[name] = json.loads(prev.read_text())       # resume after an interrupted run: map already done
            continue
        for cname, red, blue, counts in cases:
            s = session_wait()
            try:
                boot_to_menu(s, 'HALO')
                set_loadout(s, 1, 0, bots=1)              # one bot: held still, seated only for the rider shots
                set_vehicle_options(s, red, blue, counts)
                start_quick_battle(s)
                s.run(1.0)
                n = vehicle_count(s)
                vs = [vehicle(s, i) for i in range(n)]
                got = [v['place'] for v in vs]
                want = expected_spawns(m, types, red, blue, counts or [[0] * 6, [0] * 6])
                st = dict(spawned=len(got), expected=len(want), match=got == want,
                          types=sorted({v['type'] for v in vs}))
                res['settings'][cname] = st
                print(name, cname, json.dumps(st), flush=True)
                if cname == 'default':
                    s.shot('vm-%s-default' % name)
                if cname == 'custom':
                    # Actor 1 is only the seated-art subject in this test. Holding
                    # its position does not stop its AI from boarding or firing
                    # a mounted weapon; use a neutral actor throughout the case.
                    off=act_off(s)
                    s.g.write(s.sym['act']+off['size']+off['alive']+1,b'\0')
                    if riding(s,1)>=0:seat_actor(s,1,0,7)
                    if not actor_full(s,1)['alive']:
                        for _ in range(30):
                            s.run(0.5)
                            if actor_full(s,1)['alive']:break
                        else:raise RuntimeError('Vehicle fixture: bot did not respawn before hold')
                    b = actor_full(s, 1)
                    BOT_HOLD['pos'] = (b['x'], b['y'] + 0.5, b['z'])
                    place(s, 1, b['x'], b['y'] + 0.5, b['z'], 0, 3)   # hold the bot (at its spawn)
                    for t in types:
                        idx = [i for i, v in enumerate(vs) if v['type'] == t]
                        if not idx:
                            continue
                        tried = []
                        for vi in idx[:4]:             # another placement when its driver entry point is unreachable
                            r = veh_try(s, vi, t)
                            tried.append(vi)
                            if r.get('enter'):
                                break
                        r['tried'] = tried
                        r['default_spawned'] = t in res['settings']['default']['types']
                        res['types'][t] = r
                        print(name, t, json.dumps(r), flush=True)
                    res['still_running'] = in_match(s)
                    res['stack'] = stack_report(s)
                    res['stack_ok'] = (res['stack']['region'] >= STACK_MIN_REGION
                                       and res['stack']['free_min'] >= STACK_MIN_FREE)
            finally:
                s.close()
        res['ok'] = (all(v['match'] for v in res['settings'].values()) and res['settings']['none']['spawned'] == 0
                     and all(r.get('ok') for r in res['types'].values()) and res.get('still_running', False)
                     and res.get('stack_ok', False))
        allres[name] = res
        (SHOTS / ('vehmaps-%s.json' % name)).write_text(json.dumps(res, indent=1))
    ok = all(r['ok'] for r in allres.values())
    print(json.dumps({k: v['ok'] for k, v in allres.items()}, indent=1))
    (SHOTS / 'vehmaps.json').write_text(json.dumps(allres, indent=1))
    return 0 if ok else 1


# ---- gameplay fixes (private/gameplay-fixes/RESULT.md): ammo, jumps, teleporters, ladders, reachability, credits
A_WEAPON, A_MAG, A_RESERVE, A_CUR, A_FRAGS, A_PLASMAS = 40, 42, 46, 50, 51, 52
A_HEALTH, A_ALIVE, A_GROUND, A_DEATHS = 30, 34, 36, 80
AX_SIZE = 10      # game.c ActorX: s16 telefrag; u8 tp_src, blocking, lift, tuck, gfrac, ground_t, block_tp, exit_t
PICK_SIZE = 24    # game.c Pickup: s32 x, y, z; u8 kind, present, dynamic; s16 timer, respawn, mag, reserve


def tuning():
    """build/gen/tuning_data.h TW_* defines (the cooked tag numbers)."""
    import re
    txt = (GEN / 'tuning_data.h').read_text()
    return {k: int(v) for k, v in re.findall(r'#define (TW_\w+) (-?\d+)', txt)}


def act_raw(s, k, off, fmt):
    return struct.unpack(fmt, s.g.read(s.sym['act'] + k * ACTOR_SIZE + off, struct.calcsize(fmt)))


def actx(s, k):
    raw = s.g.read(s.sym['ax'] + k * AX_SIZE, AX_SIZE)
    tf, src, blk, lift, tuck, gf, gt, btp, ext = struct.unpack('<h8B', raw)
    return dict(telefrag=tf, tp_src=src, blocking=blk, lift=lift, tuck=tuck, ground_t=gt, block_tp=btp)


def pickups(s):
    n = s.g.read(s.sym['npick'], 1)[0]
    raw = s.g.read(s.sym['pick'], n * PICK_SIZE)
    out = []
    for i in range(n):
        x, y, z = struct.unpack_from('<3i', raw, i * PICK_SIZE)
        kind, present, dyn = raw[i * PICK_SIZE + 12:i * PICK_SIZE + 15]
        timer, resp, mag, res = struct.unpack_from('<4h', raw, i * PICK_SIZE + 16)
        out.append(dict(i=i, x=x / 256, y=y / 256, z=z / 256, kind=kind, present=present, dynamic=dyn, mag=mag, reserve=res))
    return out


def start_match(s, map_name=None, loadout=None, bots=None, ladders=None, retries=8):
    """Main menu -> Quick Battle (map, loadout, bots, ladders written into setup) -> START until the match runs."""
    s.tap('A', after=0.6)
    if map_name is not None:
        s.g.write(s.sym['setup'] + 6, bytes([map_index(map_name)]))
    if loadout is not None:
        s.g.write(s.sym['setup'] + 4, bytes(loadout))
    if bots is not None:
        s.g.write(s.sym['setup'], bytes([bots]))
    if ladders is not None:
        s.g.write(s.sym['setup'] + 8, bytes([ladders]))
    for _ in range(retries):
        s.tap('START', after=1.5)
        for _ in range(10):
            if in_match(s):
                s.run(0.8)
                return True
            s.run(0.5)
    return False


def leave_match(s):
    for _ in range(4):
        if not in_match(s):
            return
        quit_match(s); s.run(0.6)


def drive(s, ticks, fwd=1, strafe=0, jump_at=0, crouch_at=0, wait=True):
    """Drive the player for exactly `ticks` sim ticks (game.c dbg_drive); jump_at/crouch_at count ticks from the start."""
    s.g.write(s.sym['dbg_drive'], struct.pack('<5h', ticks, fwd, strafe, ticks - jump_at if jump_at else 0, ticks - crouch_at if crouch_at else 0))
    if wait:
        for _ in range(200):
            s.run(0.1)
            if struct.unpack('<h', s.g.read(s.sym['dbg_drive'], 2))[0] <= 0:
                break


def runup_ticks(dist):
    """Ticks a body needs to cover `dist` units from a standstill (game.c ground acceleration, 307 Q12 run)."""
    v, x, n = 0, 0, 0
    while x < dist * 4096:
        v += (307 - v) // 3
        x += v; n += 1
    return n


def ammotest():
    """Reserve ammo on spawn and respawn: every Quick Battle starting weapon (GUN 1, GUN 2 NONE)
    spawns, and respawns after a fall death, with its sourced loaded and reserve rounds (weapon
    tag magazine: rounds loaded maximum, rounds total initial - loaded; tuning_data.h) and the
    globals' MP grenades (4 frag, 0 plasma). Then the CE pickup rule: a same-weapon pickup tops
    the reserve up to rounds total maximum and the remainder stays on the ground."""
    tw = tuning()
    names = ['pistol', 'ar', 'sniper', 'rocket', 'needler', 'plasma', 'shotgun', 'ppistol', 'fuelrod', 'flamer']
    s = Session()
    out, ok = {}, True
    try:
        boot_to_menu(s, 'HALO')
        for w in range(10):
            energy = tw['TW_RESMAX_%d' % w] < 0
            want = (tw['TW_MAG_%d' % w], 0 if energy else tw['TW_RESSTART_%d' % w])
            if not start_match(s, loadout=[w, 255], bots=1):
                ok = False; out[names[w]] = dict(ok=False, error='match did not start'); continue
            got = []
            for phase in ('spawn', 'respawn'):
                if phase == 'respawn':
                    d0 = act_raw(s, 0, A_DEATHS, '<h')[0]
                    for _ in range(12):
                        s.g.write(s.sym['act'] + 4, struct.pack('<i', -120 * 4096)); s.g.write(s.sym['act'] + 16, struct.pack('<i', 0))
                        s.g.write(s.sym['act'] + A_GROUND, bytes([0])); s.run(0.1)
                        if act_raw(s, 0, A_DEATHS, '<h')[0] > d0:
                            break
                    for _ in range(30):
                        s.run(0.25)
                        if act_raw(s, 0, A_ALIVE, '<B')[0]:
                            break
                    s.run(0.3)
                wpn = list(s.g.read(s.sym['act'] + A_WEAPON, 2))
                slot = wpn.index(w) if w in wpn else 0
                mag, res = act_raw(s, 0, A_MAG + 2 * slot, '<h')[0], act_raw(s, 0, A_RESERVE + 2 * slot, '<h')[0]
                fr, pl = s.g.read(s.sym['act'] + A_FRAGS, 2)
                good = wpn[slot] == w and (mag, res) == want and (fr, pl) == (4, 0)
                got.append(dict(phase=phase, weapon=wpn, mag=mag, reserve=res, frags=fr, plasmas=pl, ok=good))
                ok = ok and good
                print('%-8s %-8s %s loaded/reserve %d/%d (want %d/%d) grenades %d/%d' % (names[w], phase, 'OK ' if good else 'FAIL', mag, res, want[0], want[1], fr, pl))
            if w == 1:
                s.shot('ammo-ar-respawn')
                # CE top-up: the AR item's 180 reserve tops 590 up to 600; 170 stay on the ground
                s.g.write(s.sym['act'] + A_RESERVE, struct.pack('<h', tw['TW_RESMAX_1'] - 10))
                s.u16('dbg_showcase', 1); s.run(0.4)
                items = [p for p in pickups(s) if p['kind'] == 1 and p['dynamic'] and p['present']]
                if items:
                    it = items[-1]
                    place(s, 0, it['x'], it['y'] + 0.3, it['z'], 0); s.run(0.6); unplace(s, 0); s.run(0.2)
                    res = act_raw(s, 0, A_RESERVE, '<h')[0]
                    after = [p for p in pickups(s) if p['i'] == it['i']][0]
                    good = res == tw['TW_RESMAX_1'] and after['present'] == 1 and after['reserve'] == tw['TW_RESSTART_1'] - 10
                    got.append(dict(phase='topup', reserve=res, item_left=after['reserve'], item_present=after['present'], ok=good))
                    ok = ok and good
                    print('ar       topup    %s reserve %d (cap %d), item keeps %d' % ('OK ' if good else 'FAIL', res, tw['TW_RESMAX_1'], after['reserve']))
            out[names[w]] = got
            leave_match(s)
    finally:
        s.close()
    (SHOTS / 'ammotest.json').write_text(json.dumps(out, indent=1))
    print('ammotest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def reach_report(m):
    return json.loads((GEN / 'maps' / m / 'reach.json').read_text())


def jumptest():
    """CE jump (cyborg_mp jump velocity 0.07, gravity 0.0035651792, airborne acceleration 0.035):
    the Wizard jump from the raised ring onto the centre structure's second floor, with fixed
    inputs (run-up from the cooked takeoff, jump at the edge), must land on that floor; then the
    cooked jump links on Battle Creek and Prisoner. Screenshots: jump-*.png."""
    s = Session()
    out, ok = {}, True
    try:
        boot_to_menu(s, 'HALO')
        for m in ('wizard', 'beavercreek', 'prisoner'):
            rep = reach_report(m)
            links = [l for l in rep['links'] if l['kind'] == 'jump' and not l.get('escape')]
            if m == 'wizard':                                                 # the centre's second floor, then two corner pedestals
                centre = [l for l in links if abs(l['landing'][0]) < 3 and abs(l['landing'][2]) < 3 and l['landing'][1] > -2.4]
                links = centre[:1] + [l for l in links if l not in centre][:2]
            else:
                links = links[:3]
            if not start_match(s, map_name=m, bots=1):
                ok = False; continue
            park_bot(s, m)
            for j, l in enumerate(links):
                ux, uy, uz = l['runup']; tx, ty, tz = l['takeoff']; lx, ly, lz = l['landing']
                yaw = yaw_to(ux, uz, lx, lz)
                place(s, 0, ux, uy + 0.3, uz, yaw); s.run(0.6); unplace(s, 0); s.run(0.15)
                import math
                n = runup_ticks(math.hypot(tx - ux, tz - uz))
                drive(s, n + 60, jump_at=max(1, n))
                a = actor(s, 0)
                good = -0.2 < a['y'] - ly < 0.35 and math.hypot(a['x'] - lx, a['z'] - lz) < 1.2   # on the target floor (or the rock just above it)
                tag = '%s-%d' % (m, j)
                out[tag] = dict(ok=good, takeoff=l['takeoff'], landing=l['landing'], ended=[round(a['x'], 2), round(a['y'], 2), round(a['z'], 2)])
                ok = ok and good
                print('%-14s %s landed at %s (target %s)' % (tag, 'OK ' if good else 'FAIL', out[tag]['ended'], l['landing']))
                s.shot('jump-' + tag)
            leave_match(s)
    finally:
        s.close()
    (SHOTS / 'jumptest.json').write_text(json.dumps(out, indent=1))
    print('jumptest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def teleporttest(maps=None):
    """Netgame teleporters (game_engine.c game_engine_update_teleporter): walking into an entrance
    puts you on its paired exit (first exit flag with the same team index); then the blocked exit:
    a bot held on the exit blocks the teleport, its telefrag count rises (white flash on its
    console), it dies at 90 ticks (players.c), and the teleport goes through. Screenshots:
    tp-<map>-*.png (the shield fields, before/after the trip)."""
    import math
    maps = maps or ['wizard', 'bloodgulch', 'chillout']
    blocked_map = 'bloodgulch' if 'bloodgulch' in maps else maps[0]
    s = Session()
    out, ok = {}, True
    try:
        boot_to_menu(s, 'HALO')
        for m in maps:
            rep = reach_report(m)
            tps = [t for t in rep['teleporters'] if t.get('exit')]
            if not tps:
                print(m, 'no teleporters'); continue
            if not start_match(s, map_name=m, bots=1):
                ok = False; continue
            s.u16('dbg_passive', 1)
            park_bot(s, m)
            t = tps[0]
            ex, ey, ez = t['entrance']; xx, xy, xz = t['exit']
            # approach from 1.6 units behind the entrance flag's facing (the pads face away from their alcove)
            fl = [f for f in json.loads((ROOT / 'assets-local' / 'maps' / m / 'netgame.json').read_text())['flags']
                  if f['type'] == 6 and f['usage_id'] == t['id']][0]
            yawf = math.pi / 2 - fl['facing']
            best = (ex - 1.6 * math.sin(yawf), ez - 1.6 * math.cos(yawf))
            sx, sz = best
            yaw = yaw_to(sx, sz, ex, ez)
            place(s, 0, sx, ey + 0.5, sz, yaw); s.run(0.5); s.shot('tp-%s-approach' % m)
            s.u16('dbg_glow_off', 1); s.run(0.2); s.shot('tp-%s-approach-noglow' % m); s.u16('dbg_glow_off', 0)
            unplace(s, 0); s.run(0.1)
            drive(s, 40)                                          # walks in, arrives, keeps the momentum a little
            a = actor(s, 0)
            d = math.hypot(a['x'] - xx, a['z'] - xz)
            good = d < 2.6 and math.hypot(a['x'] - ex, a['z'] - ez) > 4.0 and abs(a['y'] - xy) < 0.8
            out['%s-trip' % m] = dict(ok=good, entrance=t['entrance'], exit=t['exit'], ended=[round(a['x'], 2), round(a['y'], 2), round(a['z'], 2)], dist=round(d, 2))
            ok = ok and good
            print('%-12s trip    %s ended %.2f from the exit (%s)' % (m, 'OK ' if good else 'FAIL', d, out['%s-trip' % m]['ended']))
            s.shot('tp-%s-arrived' % m)
            if m == blocked_map:
                # blocked exit (a one-way pair: on Wizard's two-way pads an exit is also an entrance,
                # so standing on it sends you across): this console's player stands on the exit, the bot walks into the entrance.
                # The player sees the white flash and shake grow, is telefragged at 90, then the bot arrives.
                place(s, 0, xx, xy + 0.3, xz, 0, 1)
                place(s, 1, sx, ey + 0.5, sz, yaw); s.run(0.6)
                d0 = act_raw(s, 0, A_DEATHS, '<h')[0]
                s.u16('dbg_drive_who', 1)
                drive(s, 120, wait=False)
                unplace(s, 1)   # arm the drive before releasing the held bot to AI
                tf_seen, shot_mid, still = 0, False, False
                for _ in range(80):
                    s.run(0.1)
                    x0 = actx(s, 0)
                    tf_seen = max(tf_seen, x0['telefrag'])
                    if x0['telefrag'] > 45 and not shot_mid:
                        s.shot('tp-%s-blocked-flash' % m); shot_mid = True
                        b_ = actor(s, 1)
                        still = math.hypot(b_['x'] - xx, b_['z'] - xz) > 2.0
                    if act_raw(s, 0, A_DEATHS, '<h')[0] > d0:
                        break
                    if struct.unpack('<h', s.g.read(s.sym['dbg_drive'], 2))[0] <= 1:
                        drive(s, 120, wait=False)
                unplace(s, 0)
                s.run(1.0)
                s.u16('dbg_drive_who', 0)
                died = act_raw(s, 0, A_DEATHS, '<h')[0] > d0
                b_ = actor(s, 1)
                arrived = math.hypot(b_['x'] - xx, b_['z'] - xz) < 2.6
                nf = s.g.read(s.sym['nfeed'], 1)[0]
                feed = s.g.read(s.sym['feed'], 32)
                lines = [tuple(feed[k * 8:k * 8 + 3]) for k in range(min(nf, 4))]
                good = tf_seen >= 80 and died and arrived and shot_mid and still
                out['%s-blocked' % m] = dict(ok=good, telefrag_max=tf_seen, blocker_died=died, held_back=shot_mid and still, then_arrived=arrived, feed=lines)
                ok = ok and good
                print('%-12s blocked %s telefrag max %d, blocker (player) died %s, bot arrived after %s, feed %s' % (m, 'OK ' if good else 'FAIL', tf_seen, died, arrived, lines))
                s.shot('tp-%s-after-telefrag' % m)
            s.u16('dbg_passive', 0)
            leave_match(s)
    finally:
        s.close()
    (SHOTS / 'teleporttest.json').write_text(json.dumps(out, indent=1))
    print('teleporttest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def laddertest(maps=None):
    """Ladders (cooked climbable collision faces). LIFT (default): standing at the foot lifts you
    to the top within the expected time and leaves you standing on the landing; CLASSIC: holding
    forward into the face climbs to the same landing. Screenshots: ladder-*.png."""
    import math
    maps = maps or ['prisoner', 'wizard']
    s = Session()
    out, ok = {}, True
    try:
        boot_to_menu(s, 'HALO')
        for m in maps:
            rep = reach_report(m)
            lads = [l for l in rep['ladders'] if not l.get('skipped')]
            for mode in (0, 1):
                if not start_match(s, map_name=m, bots=1, ladders=mode):
                    ok = False; continue
                park_bot(s, m)
                for j, l in enumerate(lads[:2]):
                    bx, by, bz = l['bottom']; lx, ly, lz = l['landing']
                    nx, nz = l['normal']
                    yaw = yaw_to(bx, bz, bx - nx, bz - nz)               # facing the face
                    place(s, 0, bx, by + 0.3, bz, yaw); s.run(0.5); unplace(s, 0)
                    height = ly - by
                    limit = int(30 * (height / 2.0 + 1.5))               # lift 2 units/s + the step off
                    drive(s, limit, wait=False)                          # walk into the ladder (both modes)
                    for _ in range(int(limit / 3) + 10):                 # let go once standing on the landing
                        s.run(0.1)
                        if mode == 0 and actx(s, 0)['lift']:             # LIFT: once it has you, hands off
                            s.g.write(s.sym['dbg_drive'], struct.pack('<h', 0))
                        a = actor(s, 0)
                        if a['y'] > ly - 0.1 and s.g.read(s.sym['act'] + A_GROUND, 1)[0]:
                            s.g.write(s.sym['dbg_drive'], struct.pack('<h', 0)); break
                        if mode and struct.unpack('<h', s.g.read(s.sym['dbg_drive'], 2))[0] <= 0:
                            break
                    s.run(0.6)
                    a = actor(s, 0)
                    on = s.g.read(s.sym['act'] + A_GROUND, 1)[0]
                    good = abs(a['y'] - ly) < 0.15 and on and math.hypot(a['x'] - lx, a['z'] - lz) < 2.6     # on the landing's floor, past the lip
                    tag = '%s-%s-%d' % (m, 'classic' if mode else 'lift', j)
                    out[tag] = dict(ok=bool(good), bottom=l['bottom'], landing=l['landing'], ended=[round(a['x'], 2), round(a['y'], 2), round(a['z'], 2)],
                                    on_ground=on, ticks_allowed=limit)
                    ok = ok and bool(good)
                    print('%-20s %s ended %s (landing %s) in %d ticks' % (tag, 'OK ' if good else 'FAIL', out[tag]['ended'], l['landing'], limit))
                    s.shot('ladder-' + tag)
                leave_match(s)
        if start_match(s, map_name=maps[0], bots=1, ladders=0):    # leave the saved profile on the default (LIFT)
            leave_match(s)
    finally:
        s.close()
    (SHOTS / 'laddertest.json').write_text(json.dumps(out, indent=1))
    print('laddertest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def park_bot(s, m):
    """Hold the first bot alive at the map's last spawn point (out of the way, never below the kill plane)."""
    p = map_spawns(m)[-1]
    place(s, 1, p[0], p[1] + 0.3, p[2], 0, 1)
    s.run(0.3)


def map_spawns(m):
    import re
    src = (GEN / ('map_%s.c' % m)).read_text()
    body = re.search(r'%s_world_spawns\[\d+\] = \{(.*?)\};' % m, src, re.S).group(1)
    v = [int(x) for x in re.sub(r'/\*.*?\*/', '', body).split(',') if x.strip()]
    return [(v[i] / 256, v[i + 1] / 256, v[i + 2] / 256) for i in range(0, len(v), 4)]


def reachtest(maps=None, per_map=3, timeout=60):
    """Reachability: per map, every placement with its player/bot reachability from the cooked
    route data (build/gen/maps/<map>/reach.json), then a bot is sent to the hard ones (routes
    through a jump, drop, ladder or teleporter, and elevated power-ups) and must pick each up.
    Writes reachtest.json and a per-map table."""
    import math
    pack = [m['map'] for m in json.loads((GEN / 'map_pack.json').read_text())['maps']]
    maps = maps or pack
    table, ok = {}, True
    s = Session()
    try:
        boot_to_menu(s, 'HALO')
        for m in maps:
            rep = reach_report(m)
            items = rep['items']
            hard = [it for it in items if it['reachable'] and (it['via'] or (it['elevated'] and it['kind'] in ('over shield', 'active camouflage')))]
            must = [it for it in hard if (m, it['kind']) in (('wizard', 'over shield'), ('wizard', 'active camouflage'), ('beavercreek', 'rocket launcher'))]
            pick_list = must + [it for it in hard if it not in must]
            pick_list = pick_list[:max(per_map, len(must))]
            row = dict(total=len(items), reachable=sum(1 for it in items if it['reachable']),
                       unreachable=[dict(index=it['index'], kind=it['kind'], pos=it['pos'], reason=it.get('reason')) for it in items if not it['reachable']],
                       bot_runs=[])
            if pick_list and start_match(s, map_name=m, bots=1):
                s.u16('dbg_passive', 1)
                pp = map_spawns(m)[-1]; place(s, 0, pp[0], pp[1] + 0.3, pp[2], 0, 1)   # the player out of the way (held at a spawn)
                sp = map_spawns(m)
                for it in pick_list:
                    k = it['index']
                    import math
                    near = min(sp, key=lambda p: math.dist(p, it['pos']))      # start from the spawn nearest the item
                    place(s, 1, near[0], near[1] + 0.4, near[2], 0); s.run(0.5); unplace(s, 1)
                    # a fresh bot: pistol only, no grenades, hurt, so every kind of item is wanted
                    base = s.sym['act'] + ACTOR_SIZE
                    s.g.write(base + A_WEAPON, bytes([0, 255])); s.g.write(base + A_MAG, struct.pack('<2h', 12, 0))
                    s.g.write(base + A_RESERVE, struct.pack('<2h', 0, 0)); s.g.write(base + A_CUR, bytes([0]))
                    s.g.write(base + A_FRAGS, bytes([0, 0])); s.g.write(base + A_HEALTH, struct.pack('<h', 40))
                    for _ in range(40):                                       # wait for the item to be there
                        if pickups(s)[k]['present']:
                            break
                        s.run(0.5)
                    s.g.write(s.sym['dbg_goal'], struct.pack('<2h', 1, k))
                    t0, got = 0.0, False
                    while t0 < timeout:
                        s.run(1.0); t0 += 1.0
                        if not pickups(s)[k]['present']:
                            got = True; break
                        b = actor(s, 1)
                        if b['health'] <= 0 and not act_raw(s, 1, A_ALIVE, '<B')[0]:
                            s.run(3.5)
                    s.g.write(s.sym['dbg_goal'], struct.pack('<2h', 0, 0))
                    b = actor(s, 1)
                    row['bot_runs'].append(dict(index=k, kind=it['kind'], via=it['via'], picked=got, seconds=t0,
                                                bot_end=[round(b['x'], 2), round(b['y'], 2), round(b['z'], 2)]))
                    print('%-14s bot -> #%-2d %-18s via %-22s %s in %.0f s' % (m, k, it['kind'], ','.join(it['via'] or ['walk']), 'PICKED' if got else 'MISSED', t0))
                    if got:
                        s.shot('reach-%s-%d' % (m, k))
                    ok = ok and got
                if m == 'wizard':                                             # the centre structure's second floor (a jump-only ledge)
                    cl = [l for l in rep['links'] if abs(l['landing'][0]) < 3 and abs(l['landing'][2]) < 3 and l['landing'][1] > -2.4]
                    if cl:
                        l = cl[0]
                        near = min(sp, key=lambda p: math.dist(p, l['landing']))
                        place(s, 1, near[0], near[1] + 0.4, near[2], 0); s.run(0.5); unplace(s, 1)
                        s.g.write(s.sym['dbg_goal'], struct.pack('<2h', 2, l['b']))
                        t0, got = 0.0, False
                        while t0 < timeout:
                            s.run(1.0); t0 += 1.0
                            b = actor(s, 1)
                            if abs(b['y'] - l['landing'][1]) < 0.15 and abs(b['x']) < 3 and abs(b['z']) < 3:
                                got = True; break
                        s.g.write(s.sym['dbg_goal'], struct.pack('<2h', 0, 0))
                        row['bot_runs'].append(dict(feature='centre second floor', node=l['b'], reached=got, seconds=t0,
                                                    bot_end=[round(b['x'], 2), round(b['y'], 2), round(b['z'], 2)]))
                        print('%-14s bot -> centre second floor (jump) %s in %.0f s' % (m, 'REACHED' if got else 'MISSED', t0))
                        if got:
                            s.shot('reach-wizard-centre')
                        ok = ok and got
                s.u16('dbg_passive', 0)
                leave_match(s)
            table[m] = row
            print('%-14s placements reachable %d/%d' % (m, row['reachable'], row['total']))
            ok = ok and row['reachable'] == row['total']
    finally:
        s.close()
    (SHOTS / 'reachtest.json').write_text(json.dumps(table, indent=1))
    print('reachtest', 'OK' if ok else 'FAILED')
    return 0 if ok else 1


def creditstest():
    """Main menu -> CREDITS (below GAME DEMOS): first page, scroll to the end, back. Shots credits-*.png."""
    s = Session()
    ok = True
    try:
        boot_to_menu(s, 'HALO')
        for _ in range(4):
            tick_tap(s, 'DOWN', 2, after=0.3)                                 # MULTIPLAYER -> ... -> CREDITS
        s.shot('credits-menu')
        tick_tap(s, 'A', 2, after=0.8); s.shot('credits-first')
        top0 = s.u16('dbg_credits_top')
        for _ in range(12):
            tick_tap(s, 'DOWN', 2, after=0.2)
        s.shot('credits-last')
        top1 = s.u16('dbg_credits_top')
        tick_tap(s, 'B', 2, after=0.8); s.shot('credits-back')
        ok = top0 == 0 and top1 > 0
        print('credits first line %d, last page top %d -> %s' % (top0, top1, 'OK' if ok else 'FAIL'))
    finally:
        s.close()
    return 0 if ok else 1

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'smoke'
    if mode == 'viewmodeltest':
        sys.exit(viewmodeltest())
    elif mode == 'loadingtest':
        sys.exit(loadingtest())
    elif mode == 'playerarttest':
        sys.exit(playerarttest())
    elif mode == 'bench':
        args = [a for a in sys.argv[2:] if not a.startswith('--')]
        bench_only(int(args[0]) if args else 30, '--level' in sys.argv)
    elif mode == 'poses':
        poses()
    elif mode == 'walltest':
        sys.exit(walltest(int(sys.argv[2]) if len(sys.argv) > 2 else 120))
    elif mode == 'falltest':
        sys.exit(walltest(int(sys.argv[2]) if len(sys.argv) > 2 else 180, scripted=True))
    elif mode == 'layouttest':
        sys.exit(layouttest())
    elif mode == 'streakcost':
        streakcost()
    elif mode == 'fxshots':
        fxshots()
    elif mode == 'showcase':
        showcase()
    elif mode == 'skysweep':
        sys.exit(skysweep())
    elif mode == 'grenadetest':
        sys.exit(grenadetest())
    elif mode == 'audiotap':
        args = [a for a in sys.argv[2:] if not a.startswith('--')]
        audiotap(int(args[0]) if args else 10, args[1] if len(args) > 1 else 'audiotap')
    elif mode == 'savetest':
        sys.exit(savetest())
    elif mode == 'flickercheck':
        sys.exit(flickercheck(int(sys.argv[2]) if len(sys.argv) > 2 else 40))
    elif mode == 'decaltest':
        sys.exit(decaltest())
    elif mode == 'suicidetest':
        sys.exit(suicidetest())
    elif mode == 'loadouttest':
        sys.exit(loadouttest(sys.argv[2:]))
    elif mode == 'weapontest':
        sys.exit(weapontest())
    elif mode == 'powertest':
        sys.exit(powertest())
    elif mode == 'lobby':
        sys.exit(lobby())
    elif mode == 'sensors':
        sensors()
    elif mode == 'motion':
        motion_mapping()
    elif mode == 'loopback':
        loopback(int(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif mode == 'ammotest':
        sys.exit(ammotest())
    elif mode == 'jumptest':
        sys.exit(jumptest())
    elif mode == 'teleporttest':
        sys.exit(teleporttest(sys.argv[2:] or None))
    elif mode == 'laddertest':
        sys.exit(laddertest(sys.argv[2:] or None))
    elif mode == 'reachtest':
        sys.exit(reachtest(sys.argv[2:] or None))
    elif mode == 'creditstest':
        sys.exit(creditstest())
    elif mode == 'vehicletest':
        sys.exit(vehicletest())
    elif mode == 'bansheetest':
        sys.exit(bansheetest())
    elif mode == 'wraithshots':
        sys.exit(wraithshots())
    elif mode == 'vehwatch':
        vehwatch()
    elif mode == 'vehspawn':
        sys.exit(vehspawn())
    elif mode == 'vehmaps':
        sys.exit(vehmaps())
    elif mode == 'determinism':
        args = [a for a in sys.argv[2:] if not a.startswith('--')]
        determinism(int(args[0]) if args else 900, '--selftest' in sys.argv)
    else:
        smoke()
