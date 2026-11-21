"""Verified checkpoints for the expensive owned-source vehicle render stages.

Dependency discovery is conservative: every static local import, including imports
inside functions, is followed. Metadata/placements run separately on every prepare.
Legacy stamps without output hashes are deliberately not trusted.
"""
import ast
import hashlib
import json
import os
import platform
import sys
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = 'hce-vehicle-checkpoint-2'


@contextmanager
def writer_lock(work):
    """One writer per reusable work area; the OS releases it on cancellation."""
    work=Path(work);work.mkdir(parents=True,exist_ok=True)
    with (work/'writer.lock').open('a+b') as stream:
        stream.seek(0,2)
        if not stream.tell():stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError('Vehicle work is already in use or cannot be locked: '+str(work)) from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def recipe_files(root, seeds=None):
    """Static local dependency closure of the model/sprite producers, not all art."""
    root = Path(root).resolve()
    bake = root / 'tools/bake'
    pipe = bake / 'vehicle_pipeline'
    pending = list(seeds) if seeds is not None else list(pipe.glob('*.py')) + [bake / 'bake_vehicles.py', bake / 'vehicle_fidelity.py']
    found = {Path(__file__).resolve()}
    search = [pipe, bake, root / 'tools', root / 'tools/extract', root]

    def local_module(name, parent):
        if not name:
            return []
        relative = Path(*name.split('.'))
        result = []
        for base in [parent, *search]:
            for candidate in (base / relative.with_suffix('.py'), base / relative / '__init__.py'):
                if candidate.is_file():
                    candidate = candidate.resolve()
                    candidate.relative_to(root)
                    result.append(candidate)
                    # Importing package.mesh first executes every real parent
                    # package initializer, including its own local imports.
                    for length in range(1,len(relative.parts)):
                        initializer=base/Path(*relative.parts[:length])/'__init__.py'
                        if initializer.is_file():result.append(initializer.resolve())
        return result

    while pending:
        path = pending.pop().resolve()
        if path in found:
            continue
        found.add(path)
        tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    pending.extend(local_module(alias.name, path.parent))
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ''
                parent=path.parent
                for _ in range(max(0,node.level-1)):parent=parent.parent
                pending.extend(local_module(base, parent))
                for alias in node.names:
                    pending.extend(local_module('.'.join(filter(None, [base, alias.name])), parent))
    return sorted(found)


def environment_versions():
    # Python/Pillow/NumPy affect source quantisation and sheet assembly.
    from importlib.metadata import version
    return dict(python=sys.version, platform=platform.platform(),
                pillow=version('Pillow'), numpy=version('numpy'))


def contract_digest(path, names):
    """Bind a receipt to the actual required input/output contract code."""
    tree=ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    functions={node.name:node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name in names}
    if set(functions)!=set(names):raise ValueError('Vehicle cache contract function missing')
    body='\n'.join(ast.dump(functions[name],include_attributes=False) for name in sorted(names))
    return hashlib.sha256(body.encode()).hexdigest()


def output_records(paths):
    records = {}
    for path in sorted(set(Path(p).resolve() for p in paths)):
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError('Missing or empty vehicle stage output: ' + str(path))
        records[str(path)] = digest(path)
    if not records:
        raise ValueError('Vehicle stage produced no declared outputs')
    return records


def verify(stamp, identity, command):
    """Return a short miss reason; an empty reason is a verified cache hit."""
    try:
        record = json.loads(Path(stamp).read_text())
        if not isinstance(record,dict):return 'checkpoint is not a record'
        if record.get('schema') != SCHEMA:
            return 'checkpoint has no verified output inventory'
        if record.get('input_identity') != identity or record.get('command') != list(map(str, command)):
            return 'source recipe or command changed'
        outputs = record.get('outputs')
        if not isinstance(outputs,dict) or not outputs:
            return 'checkpoint output inventory is empty'
        for name, expected in outputs.items():
            path = Path(name)
            if not path.is_file():
                return 'output missing: ' + path.name
            if digest(path) != expected:
                return 'output changed: ' + path.name
        return ''
    except (OSError, ValueError, TypeError):
        return 'no readable verified checkpoint'


def save(stamp, identity, command, paths, seconds):
    record = dict(schema=SCHEMA, input_identity=identity, command=list(map(str, command)),
                  outputs=output_records(paths), seconds=round(seconds, 3),
                  completed_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    stamp = Path(stamp)
    temporary = stamp.with_name(stamp.name + '.tmp')
    temporary.write_text(json.dumps(record, indent=2) + '\n')
    os.replace(temporary, stamp)
    return record
