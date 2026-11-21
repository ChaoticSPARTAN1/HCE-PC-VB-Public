"""Paths shared by Python and Blender; source code never receives bake outputs."""
import os,sys
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(PROJECT/'tools/bake'))
import sources
BAKED=sources.OUT
WORK=Path(os.environ.get('HCE_BV_ROOT',sources.OUT/'vehicle_work')).resolve()
if not sources.is_output_path(WORK):raise ValueError('Vehicle work must stay in ignored project output folders')
