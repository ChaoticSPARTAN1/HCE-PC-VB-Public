"""Installer preflight ordering and live progress, without source-media bakes."""
import json
import os
import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from installer import core


class InstallerActivityTests(unittest.TestCase):
    def test_broken_output_pipe_cannot_report_success(self):
        class BrokenPipe:
            def __iter__(self):raise OSError('injected pipe failure')
            def close(self):pass
        class Child:
            stdout=BrokenPipe()
            def poll(self):return 0
            def wait(self):return 0
        ctx=core.Context(lambda *_:None)
        with patch.object(core.subprocess,'Popen',return_value=Child()):
            with self.assertRaisesRegex(core.StepFailed,'output could not be read'):
                core.run(ctx,['injected-child'],dict(os.environ),'broken reader')
        self.assertIsNone(ctx.proc)

    @unittest.skipUnless(os.name=='nt','Windows installer child-tree cancellation')
    def test_cancel_silent_child_tree_returns_without_orphan(self):
        ready=threading.Event();children=[];result=[]
        def emit(kind,data):
            if kind=='log' and data['text'].startswith('CHILD_PID='):
                children.append(int(data['text'].split('=',1)[1]));ready.set()
        ctx=core.Context(emit)
        script='import subprocess,sys,time; p=subprocess.Popen([sys.executable,"-B","-c","import time; time.sleep(30)"]); print("CHILD_PID="+str(p.pid),flush=True); time.sleep(30)'
        def worker():
            try:core.run(ctx,[sys.executable,'-B','-c',script],dict(os.environ),'cancel test')
            except BaseException as error:result.append(error)
        thread=threading.Thread(target=worker,daemon=True);thread.start()
        try:
            self.assertTrue(ready.wait(5),'test child did not start')
            ctx.cancel();thread.join(5)
            self.assertFalse(thread.is_alive(),'cancel left the output reader blocked')
            self.assertTrue(result and isinstance(result[0],core.Cancelled))
            self.assertIsNone(ctx.proc)
            import ctypes
            from ctypes import wintypes
            kernel=ctypes.windll.kernel32
            kernel.OpenProcess.restype=wintypes.HANDLE
            handle=kernel.OpenProcess(0x1000,False,children[0])
            if handle:
                code=wintypes.DWORD()
                try:
                    self.assertTrue(kernel.GetExitCodeProcess(handle,ctypes.byref(code)))
                    self.assertNotEqual(259,code.value,'cancel left a live grandchild')
                finally:kernel.CloseHandle(handle)
        finally:
            if thread.is_alive():ctx.cancel();thread.join(5)

    def test_preflight_precedes_player_and_vehicle_work(self):
        settings=json.loads(json.dumps(core.DEFAULTS))
        settings['maps']=['beavercreek'];settings['blender']='blender'
        report=dict(available=['beavercreek'],maps={'beavercreek':dict(status='ok',path='owned.map')})
        commands=[cmd for _,_,cmds in core.steps(settings,report) for cmd in cmds]
        scripts=[next((str(a) for a in cmd if str(a).endswith('.py')),'') for cmd in commands]
        self.assertEqual(['tools/source_vehicle_metadata.py','tools/source_vehicle_metadata.py','tools/bake_vehicle_combat.py'],scripts[:3])
        self.assertIn('--check-only',commands[0])
        self.assertLess(scripts.index('tools/bake_vehicle_combat.py'),scripts.index('tools/bake/bake_all.py'))
        self.assertLess(scripts.index('tools/bake_vehicle_combat.py'),scripts.index('tools/bake/bake_vehicle_pipeline.py'))
        self.assertEqual(1,scripts.count('tools/bake_vehicle_combat.py'))

    def test_silent_child_emits_activity_and_exact_exit_timing(self):
        events=[];ctx=core.Context(lambda kind,data:events.append((kind,data)))
        core.run(ctx,[sys.executable,'-B','-c','import time; print("ready",flush=True); time.sleep(2.2)'],dict(os.environ),'test child')
        activity=[data for kind,data in events if kind=='activity']
        timings=[data for kind,data in events if kind=='tool_timing']
        self.assertTrue(activity)
        self.assertGreaterEqual(activity[0]['quiet'],1.9)
        self.assertEqual(1,len(timings));self.assertEqual(0,timings[0]['exit_code'])
        self.assertGreaterEqual(timings[0]['seconds'],2.1)
        self.assertIsNone(ctx.proc)
        self.assertTrue(any(kind=='log' and data['text']=='ready' for kind,data in events))

    def test_failed_child_still_records_timing_and_propagates_error(self):
        events=[];ctx=core.Context(lambda kind,data:events.append((kind,data)))
        with self.assertRaises(core.StepFailed):
            core.run(ctx,[sys.executable,'-B','-c','raise SystemExit(3)'],dict(os.environ),'test failure')
        self.assertEqual(3,next(data['exit_code'] for kind,data in events if kind=='tool_timing'))


if __name__=='__main__':unittest.main()
