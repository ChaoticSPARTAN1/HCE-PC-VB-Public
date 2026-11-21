"""Small no-render regression tests for verified vehicle resume boundaries."""
import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

import vehicle_cache as cache

ROOT = Path(__file__).resolve().parents[1]


class VehicleCacheTests(unittest.TestCase):
    def test_writer_lock_releases_and_rejects_second_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            with cache.writer_lock(folder):
                with self.assertRaises(ValueError):
                    with cache.writer_lock(folder):pass
            with cache.writer_lock(folder):pass

    def test_output_corruption_missing_and_legacy_stamp(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            output = folder/'frame.png'; output.write_bytes(b'actual rendered pixels')
            stamp = folder/'stage.json'; command = ['blender','--threads','2']
            cache.save(stamp,'source-identity',command,[output],3.25)
            self.assertEqual('',cache.verify(stamp,'source-identity',command))
            self.assertTrue(cache.verify(stamp,'changed-source',command))
            self.assertTrue(cache.verify(stamp,'source-identity',['blender','--threads','1']))
            output.write_bytes(b'damaged rendered pixels')
            self.assertIn('changed',cache.verify(stamp,'source-identity',command))
            output.unlink()
            self.assertIn('missing',cache.verify(stamp,'source-identity',command))
            stamp.write_text(json.dumps(dict(stage='tiers-warthog',input_identity='source-identity')))
            self.assertIn('no verified output',cache.verify(stamp,'source-identity',command))
            stamp.write_text('[]')
            self.assertTrue(cache.verify(stamp,'source-identity',command))
            stamp.write_text(json.dumps(dict(schema=cache.SCHEMA,input_identity='source-identity',command=command,outputs=['not a mapping'])))
            self.assertTrue(cache.verify(stamp,'source-identity',command))

    def test_render_import_closure_excludes_audio_and_first_person(self):
        files = cache.recipe_files(ROOT,[ROOT/'tools/bake/vehicle_pipeline/run_blender.py'])
        names = {str(p.relative_to(ROOT)).replace('\\','/') for p in files}
        self.assertIn('tools/bake/vehicle_pipeline/scene_checkpoint.py',names)
        self.assertIn('tools/bake/vehicle_pipeline/detail_bpy.py',names)
        self.assertIn('tools/bake/sources.py',names)
        self.assertFalse(any('/audio/' in p or 'viewmodel' in p or 'muzzle' in p for p in names))

    def test_transitive_import_added_to_recipe(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);pipe=root/'tools/bake/vehicle_pipeline';pipe.mkdir(parents=True)
            (pipe/'producer.py').write_text('import helper\n')
            (pipe/'helper.py').write_text('from nested import geometry\n')
            (pipe/'nested').mkdir();(pipe/'nested/geometry.py').write_text('BUDGET=95\n')
            files=cache.recipe_files(root,[pipe/'producer.py'])
            self.assertIn((pipe/'nested/geometry.py').resolve(),files)

    def test_package_initializers_and_parent_relative_imports(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();pipe=root/'tools/bake/vehicle_pipeline'
            package=pipe/'package';(package/'child').mkdir(parents=True)
            (pipe/'producer.py').write_text('import package.child.mesh\n')
            (package/'__init__.py').write_text('from . import colors\n')
            (package/'colors.py').write_text('COLOR=4\n')
            (package/'helpers.py').write_text('BUDGET=95\n')
            (package/'child/__init__.py').write_text('# child package\n')
            (package/'child/mesh.py').write_text('from .. import helpers\n')
            files=cache.recipe_files(root,[pipe/'producer.py'])
            for name in ('__init__.py','colors.py','helpers.py','child/__init__.py','child/mesh.py'):
                self.assertIn(package/name,files)

    def test_cinematic_far_output_is_required_and_hash_verified(self):
        source=ast.parse((ROOT/'tools/bake/bake_vehicle_pipeline.py').read_text())
        function=next(n for n in ast.walk(source) if isinstance(n,ast.FunctionDef) and n.name=='stage_outputs')
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            work=Path(folder).resolve();(work/'out').mkdir();(work/'work/cinematic_plus').mkdir(parents=True)
            near=work/'out/warthog_cinematic.json';far=work/'out/warthog_cinematic_far.json'
            near.write_text('near geometry');far.write_text('far geometry')
            scope=dict(work=work,a=SimpleNamespace(vehicles=['warthog']),original=['warthog'])
            exec(compile(ast.fix_missing_locations(ast.Module(body=[function],type_ignores=[])),'actual-output-contract','exec'),scope)
            outputs=scope['stage_outputs']('cinematic-parts')
            self.assertIn(far,outputs)
            stamp=work/'stamp.json';cache.save(stamp,'recipe',['producer'],outputs,1.)
            far.write_text('corrupt far geometry')
            self.assertIn('changed',cache.verify(stamp,'recipe',['producer']))
            far.unlink()
            self.assertIn('missing',cache.verify(stamp,'recipe',['producer']))
            with self.assertRaises(ValueError):cache.output_records(scope['stage_outputs']('cinematic-parts'))

    def test_stage_input_scope_and_sheet_routing(self):
        # Compile the actual nested recipe function without invoking a producer,
        # loading source media, or creating output under the real project.
        source=ast.parse((ROOT/'tools/bake/bake_vehicle_pipeline.py').read_text())
        function=next(n for n in ast.walk(source) if isinstance(n,ast.FunctionDef) and n.name=='stage_identity')
        with tempfile.TemporaryDirectory() as folder:
            work=Path(folder)
            for name in ('work/src','work/cinematic','params','out','work/detail_source','work/detail_sprites/warthog','work/sprites/warthog_tyre'):
                (work/name).mkdir(parents=True,exist_ok=True)
            inputs={'work/src/warthog.json':b'{"geometry":1,"bases":[{"file":"warthog_base0.png"}]}','work/src/warthog_base0.png':b'albedo',
                    'params/warthog.json':b'parameters','out/warthog_cinematic.json':b'cinematic',
                    'work/detail_source/warthog.json':b'{"geometry":2,"bases":[]}',
                    'work/detail_sprites/warthog/cells.json':b'detail frames',
                    'work/sprites/warthog_tyre/cells.json':b'tyre frames'}
            for name,value in inputs.items():(work/name).write_bytes(value)
            import hashlib
            scope=dict(work=work,identity='conservative-source-recipe',render_recipe={'renderer':'unchanged'},
                       vehicle_cache=cache,ROOT=ROOT,digest=cache.digest,hashlib=hashlib,json=json,Path=Path)
            exec(compile(ast.fix_missing_locations(ast.Module(body=[function],type_ignores=[])),'actual-stage-recipe','exec'),scope)
            recipe=scope['stage_identity'];command=['blender','--threads','2']
            original=recipe('tiers-warthog',command)
            scope['identity']='unrelated-FP-source-edit'
            self.assertEqual(original,recipe('tiers-warthog',command))
            for name in ('work/src/warthog.json','work/src/warthog_base0.png','params/warthog.json','out/warthog_cinematic.json'):
                path=work/name;old=path.read_bytes();path.write_bytes(old.replace(b'"geometry":1',b'"geometry":3') if name=='work/src/warthog.json' else old+b'changed')
                self.assertNotEqual(original,recipe('tiers-warthog',command),name)
                path.write_bytes(old)
            # Sheet assembly must include its own frame data, not fall through
            # to the coarse source identity because the name contains a hyphen.
            for stage,frame,script in [('detail-sheet-warthog','work/detail_sprites/warthog/cells.json','detail_sheet.py'),
                                       ('tyre-sheet-warthog','work/sprites/warthog_tyre/cells.json','tyre_sheet.py')]:
                cmd=[sys.executable,'-B','-W','ignore',str(ROOT/'tools/bake/vehicle_pipeline'/script),'warthog']
                before=recipe(stage,cmd);path=work/frame;path.write_bytes(path.read_bytes()+b'changed')
                self.assertNotEqual(before,recipe(stage,cmd))


if __name__=='__main__':unittest.main()
