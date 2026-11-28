"""Run a local workbench or prepare and inspect its portable import packages."""
import argparse
import hashlib
from http.server import ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path

from .importer import ImportManifest, pack, portable_input
from .note_contracts import json_value
from .note_store import NoteReviewStore, _safe
from .server import AnnotationStore, image_info, make_handler
from .tree_server import make_handler as tree_handler
from .tree_store import TreeReviewStore


def demo(out):
    out = _safe(portable_input(out), writing=True)
    out.mkdir(parents=True, exist_ok=False)
    source = out / 'source'
    source.mkdir()
    matrices = [
        [('heading', [12, 12, 348, 47], '地理实验记录', 'title', None),
         ('observation', [12, 59, 348, 96], '把两支温度计放在阳影里。', 'paragraph', 'heading'),
         ('blank', [12, 104, 348, 138], None, 'unknown', None)],
        [('section', [12, 12, 348, 47], '比较测量结果', 'section_heading', None),
         ('step', [12, 59, 348, 96], '同一时刻分别读数。', 'list_item', 'section')],
    ]
    pages = []
    for index, items in enumerate(matrices, 1):
        image = f'page-{index}.png'
        (source / image).write_bytes(files('docannotate').joinpath('demo_data', image).read_bytes())
        regions = [dict(id=rid, bbox=bbox, text=value, role=role, parent_id=parent)
                   for rid, bbox, value, role, parent in items]
        pages.append(dict(id=f'page-{index}', image=image, regions=regions))
    manifest = source / 'manifest.json'
    manifest.write_text(json.dumps(dict(schema_version='document-annotation-input-1.0',
        dataset_id='synthetic-demo', dataset_version='2', documents=[dict(id='demo', pages=pages)]),
        ensure_ascii=False, indent=2), encoding='utf-8')
    pack(manifest, out / 'package', 'notes')
    pack(manifest, out / 'hierarchy-package', 'hierarchy')


def configuration(package, workspace):
    if package is None:
        return 'ocr', AnnotationStore(workspace)
    header = json_value((portable_input(package) / 'manifest.json').read_bytes())
    if header['schema_version'] == 'note-evaluation-draft-1.0':
        return 'notes', NoteReviewStore(package, workspace)
    if header['schema_version'] == 'hierarchy-review-package-1.0':
        return 'hierarchy', TreeReviewStore(package, workspace)
    raise ValueError('UNSUPPORTED_PACKAGE')


def add_images(workspace, files):
    """Seed empty transcription pages with provenance for manual box drawing."""
    store = AnnotationStore(workspace)
    for file in files:
        path = portable_input(file)
        raw = path.read_bytes()
        width,height,mime = image_info(raw)
        image_hash = hashlib.sha256(raw).hexdigest()
        name = ('page.png' if mime=='image/png' else 'page.jpg')
        page = dict(page_id='manual-'+image_hash[:20], source_image=name, image=name,
                    width=width, height=height, source_sha256=image_hash)
        packet = dict(page=page, backend='manual-seed', backend_version='1', model='none',
                      model_revision='none', decoder='none', spans=[])
        saved = store.import_pair(path.name,raw,'manual-blank-page.json',json.dumps(packet).encode('utf-8'))
        print(saved.sample_id)


def main(argv=None):
    p = argparse.ArgumentParser(prog='docannotate', description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    demo_parser = sub.add_parser('demo', help='create a synthetic package for both types of review')
    demo_parser.add_argument('--out', type=Path, required=True)
    pack_parser = sub.add_parser('pack', help='pack a portable dataset manifest and its page images')
    pack_parser.add_argument('--manifest', type=Path, required=True)
    pack_parser.add_argument('--out', type=Path, required=True)
    pack_parser.add_argument('--mode', choices=('notes', 'hierarchy'), default='notes')
    seed_parser = sub.add_parser('add-images', help='start manual transcription from PNG/JPEG without OCR')
    seed_parser.add_argument('--workspace', type=Path, required=True)
    seed_parser.add_argument('images', nargs='+', type=Path)
    sub.add_parser('schema', help='print JSON Schema for the portable import manifest')
    for name in ('serve', 'status', 'export'):
        parser = sub.add_parser(name)
        parser.add_argument('--package', type=Path, help='omit to use the OCR transcription workspace')
        parser.add_argument('--workspace', type=Path, required=True)
        if name == 'serve':
            parser.add_argument('--port', type=int, default=8778)
        if name == 'export':
            parser.add_argument('--out', type=Path, required=True)
    a = p.parse_args(argv)
    try:
        if a.command == 'demo':
            demo(a.out)
            print(a.out)
        elif a.command == 'pack':
            print(json.dumps(pack(a.manifest, a.out, a.mode), ensure_ascii=False, indent=2))
        elif a.command == 'schema':
            print(json.dumps(ImportManifest.model_json_schema(), ensure_ascii=False, indent=2))
        elif a.command == 'add-images':
            add_images(a.workspace,a.images)
        else:
            if a.command in ('status', 'export') and not a.workspace.is_dir():
                raise ValueError('WORKSPACE_MUST_BE_INITIALIZED_BY_SERVE')
            mode, store = configuration(a.package, a.workspace)
            if a.command == 'serve':
                if mode == 'notes':
                    handler = make_handler(AnnotationStore(store.root / 'ocr-workspace'), store)
                elif mode == 'hierarchy':
                    handler = tree_handler(store)
                else:
                    handler = make_handler(store)
                with ThreadingHTTPServer(('127.0.0.1', a.port), handler) as server:
                    server.daemon_threads = True
                    print(f'Document review ({mode}) http://127.0.0.1:{server.server_port}/', flush=True)
                    server.serve_forever()
            elif a.command == 'status':
                data = {'notes': lambda: store.list_pages(), 'hierarchy': lambda: store.queue(),
                        'ocr': lambda: store.list_datasets()}[mode]()
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                target = _safe(portable_input(a.out), writing=True)
                if a.package and target.is_relative_to(portable_input(a.package)):
                    raise ValueError('EXPORT_MUST_BE_OUTSIDE_SOURCE_PACKAGE')
                data = store.export()
                if mode == 'ocr':
                    data = data.model_dump(mode='json')
                raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
                with target.open('xb') as file:
                    file.write(raw)
                print(target)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, KeyError) as exc:
        p.exit(2, f'docannotate: {exc}\n')
    return 0
