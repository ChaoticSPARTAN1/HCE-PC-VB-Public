#!/usr/bin/env python3
"""Play every arena in Lemur in turn and tabulate the measured frame rate."""
import json
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
seconds = sys.argv[1] if len(sys.argv) > 1 else "12"
rows = []
for arena in range(19):
    out = os.path.join("build", "game", "sweep_%02d" % arena)
    code = subprocess.call([sys.executable, "tools/lemur_play.py", "--arena-steps", str(arena),
                            "--seconds", seconds, "--out", out, "--port", str(8820 + arena)],
                           cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    path = os.path.join(ROOT, out + ".json")
    if code != 0 or not os.path.exists(path):
        rows.append({"arena": arena, "failed": True, "code": code})
        print("%2d FAILED (exit %d)" % (arena, code), flush=True)
        continue
    data = json.load(open(path))
    play = data["play"]
    row = {"arena": arena, "reached": data["after_menus"]["arena"], "fps": play["fps"],
           "worst_ms": play["worst_frame_ms"], "at_15fps": play["share_at_15fps_or_better"]}
    rows.append(row)
    print("%2d arena %2d  %5.2f FPS  worst %5.1f ms  %3d%% of frames at 15 FPS or better" % (
        arena, row["reached"], row["fps"], row["worst_ms"], row["at_15fps"] * 100), flush=True)
with open(os.path.join(ROOT, "build", "game", "sweep.json"), "w") as f:
    json.dump(rows, f, indent=1)
good = [r for r in rows if not r.get("failed")]
if good:
    print("arenas measured %d of 19; lowest %.2f FPS, highest %.2f FPS, worst frame %.1f ms" % (
        len(good), min(r["fps"] for r in good), max(r["fps"] for r in good),
        max(r["worst_ms"] for r in good)))
