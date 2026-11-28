"""Convert portable image/region manifests to the existing review contracts."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .note_contracts import ROLES, digest, json_value, sha_text, validate_packet
from .note_store import _bytes, _safe, sha
from .server import image_info
from .tree_contracts import Node, Packet, validate_packet as validate_tree


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


Identifier = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')]


class Region(Model):
    id: Identifier
    bbox: list[int | float] = Field(min_length=4, max_length=4)
    text: str | None = Field(default=None, max_length=100000)
    role: str = 'unknown'
    parent_id: Identifier | None = None


class Page(Model):
    id: Identifier
    image: str = Field(min_length=1)
    regions: list[Region] = Field(default_factory=list, max_length=2000)


class Document(Model):
    id: Identifier
    pages: list[Page] = Field(min_length=1)


class ImportManifest(Model):
    schema_version: Literal['document-annotation-input-1.0']
    dataset_id: Identifier
    dataset_version: str = Field(min_length=1, max_length=100)
    documents: list[Document] = Field(min_length=1)


def relative_file(root, name):
    path = PurePosixPath(name)
    if not path.parts or path.is_absolute() or '..' in path.parts or '\\' in name or PureWindowsPath(name).drive:
        raise ValueError('IMAGE_PATH_MUST_BE_PORTABLE')
    return _safe(root / path)


def portable_input(path):
    if '..' in path.parts:
        raise ValueError('UNSAFE_PATH')
    return _safe(Path(os.path.abspath(path)))


def artifacts_for(page, dataset, raw, width, height, mime):
    if not page.regions:
        raise ValueError(f'{page.id}: note review requires seeded boxes; hierarchy review supports drawing from a blank page')
    matches = {}
    rows, detections = [], []
    for order, item in enumerate(page.regions):
        x1, y1, x2, y2 = item.bbox
        if item.id in matches or item.role not in ROLES or (item.parent_id is not None and item.parent_id not in matches):
            raise ValueError(f'{page.id}: expected unique region IDs, supported roles, and parents before children')
        depth = 0 if item.parent_id is None else matches[item.parent_id] + 1
        matches[item.id] = depth
        polygon = [x1, y1, x2, y1, x2, y2, x1, y2]
        det = dict(anno_id=item.id, category_type=item.role, order=order, ignore=False, poly=polygon)
        if item.text is not None:
            det['text'] = item.text
        detections.append(det)
        rows.append(dict(id=item.id, upstream_anno_id=item.id, source_record_index=order, source_category=item.role,
            source_order=order, source_ignore=False, poly=polygon, bbox=item.bbox,
            normalized_bbox=[x1/width, y1/height, x2/width, y2/height],
            text=item.text, source_text=item.text, source_text_field='text' if item.text is not None else None,
            text_sha256=sha_text(item.text) if item.text is not None else None, text_provenance='imported_unverified',
            role=item.role, parent_id=item.parent_id, parent_status='proposed' if item.parent_id else
            'page_local_root_or_external_parent_unknown', level=depth, reading_order=order,
            structure_provenance='imported_unverified', subunits=[], original_emphasis=None,
            suggested_emphasis=None, notes='',
            review=dict(text_confirmed=False, bbox_confirmed=False, structure_confirmed=False, known_empty_confirmed=False)))
    relations = [dict(source=a.id, target=b.id, kind='reading_next', provenance='imported_unverified')
                 for a, b in zip(page.regions, page.regions[1:])]
    relations.extend(dict(source=r.parent_id, target=r.id, kind='parent_of', provenance='imported_unverified')
                     for r in page.regions if r.parent_id is not None)
    ext = 'png' if mime == 'image/png' else 'jpg'
    image_path = f'images/{page.id}.{ext}'
    source = dict(page_info=dict(image_path=page.image), layout_dets=detections)
    packet = dict(schema_version='note-evaluation-draft-1.0', page_id=page.id,
        purpose='evaluation_reference_preparation_only', training_eligible=False, human_verified=False,
        status='draft_pending_human', image=dict(path=image_path, width=width, height=height, sha256=sha(raw)),
        source=dict(repo=dataset.dataset_id, revision=dataset.dataset_version, filename=page.image,
                    source_record_sha256=digest(source), writer_identity='unknown'),
        quality=dict(human_confirmed=False, observations=''), regions=rows, relations=relations, source_relations=[],
        review=dict(reviewer=None, notes='', provenance='not_started', text_complete=False, bbox_complete=False,
                    structure_complete=False, verified_human=False))
    validate_packet(packet, packet)
    return {image_path: raw, f'annotations/{page.id}.json': _bytes(packet), f'source-records/{page.id}.json': _bytes(source)}


TREE_ROLES = dict(title='heading', section_heading='heading', heading='heading', list_item='list_item',
                  caption='caption', paragraph='body', body='body')


def hierarchy_document(document, bundle, manifest_hash, staging):
    nodes, images, heads, unknown_text = [], [], [], []
    for index, (page, (raw, width, height, mime)) in enumerate(bundle):
        ext = 'png' if mime == 'image/png' else 'jpg'
        path = f'images/{document.id}/{index}.{ext}'
        write_item(staging, path, raw)
        images.append(dict(page=index, width=width, height=height, path=path, sha256=sha(raw)))
        for region in page.regions:
            if region.role not in ROLES | TREE_ROLES.keys():
                raise ValueError(f'{page.id}: unsupported region role')
            if region.text is None:
                unknown_text.append(region.id)
            node = Node(id=region.id, page=index, text=region.text if region.text is not None else '',
                        bbox=region.bbox, kind=TREE_ROLES.get(region.role, 'other'), parent_id=region.parent_id,
                        source_ids=[region.id]).model_dump()
            nodes.append(node)
            heads.append(dict(id=region.id, page=index, source_text=region.text or '',
                              source_text_known=region.text is not None, audit_flags=[], focus=False))
    ids = [n['id'] for n in nodes]
    draft = Packet(doc_id=document.id, nodes=nodes, order=ids).model_dump()
    source = dict(schema_version='hierarchy-review-source-1.0', doc_id=document.id, cohort='imported',
        heading_ids=ids, headings=heads, pages=images, initial=draft, priority=False, selection='imported_document',
        reference_exposure='input_candidates_only', binding=dict(source_manifest_sha256=manifest_hash),
        comparisons={}, unknown_text_ids=unknown_text, training_eligible=False, human_verified=False)
    validate_tree(draft, source)
    path = f'documents/{document.id}.json'
    raw = _bytes(source)
    write_item(staging, path, raw)
    return dict(doc_id=document.id, cohort='imported', priority=False, priority_reason=[], rank=0,
                path=path, sha256=sha(raw))

def write_item(staging, path, raw):
    target = staging / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as handle:
        handle.write(raw)


def images_for(document, root, seen_pages):
    for page in document.pages:
        if page.id in seen_pages:
            raise ValueError('DUPLICATE_PAGE')
        seen_pages.add(page.id)
        image = relative_file(root, page.image).read_bytes()
        yield page, (image, *image_info(image))


def stage_dataset(dataset, root, mode, manifest_hash, staging):
    ids, seen_pages, seen_images = set(), set(), set()
    members = []
    for document in dataset.documents:
        if document.id in ids:
            raise ValueError('DUPLICATE_DOCUMENT')
        ids.add(document.id)
        bundle = images_for(document, root, seen_pages)
        if mode == 'hierarchy':
            members.append(hierarchy_document(document, bundle, manifest_hash, staging))
            continue
        for page, (image, width, height, mime) in bundle:
            image_hash = sha(image)
            if image_hash in seen_images:
                raise ValueError('DUPLICATE_NOTE_IMAGE')
            seen_images.add(image_hash)
            page_files = artifacts_for(page, dataset, image, width, height, mime)
            for path, raw in page_files.items():
                write_item(staging, path, raw)
            members.append(dict(id=page.id, subject=document.id, artifacts={
                kind: dict(path=path, sha256=sha(page_files[path]))
                for kind,path in zip(('image','annotation','source_record'),page_files,strict=True)}))
    return members

def pack(manifest_path: Path, output: Path, mode: str):
    manifest_path = portable_input(manifest_path)
    root = manifest_path.parent
    output = _safe(portable_input(output), writing=True)
    if mode not in ('notes', 'hierarchy') or output.exists() or root.is_relative_to(output):
        raise ValueError('NEW_OUTPUT_DIRECTORY_REQUIRED')
    raw_manifest = manifest_path.read_bytes()
    dataset = ImportManifest.model_validate(json_value(raw_manifest))
    manifest_hash = sha(raw_manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.docannotate-', dir=output.parent) as folder:
        staging = Path(folder)
        members = stage_dataset(dataset, root, mode, manifest_hash, staging)
        meta = dict(training_eligible=False, human_verified=False, input_manifest_sha256=manifest_hash,
                    dataset_id=dataset.dataset_id, dataset_version=dataset.dataset_version)
        if mode == 'notes':
            meta.update(schema_version='note-evaluation-draft-1.0', page_count=len(members), members=members)
        else:
            meta.update(schema_version='hierarchy-review-package-1.0', documents=members, image_root='images',
                        image_root_base='package', purpose='human_structure_review_candidates')
        write_item(staging, 'manifest.json', _bytes(meta))
        output.mkdir(exist_ok=False)
        for child in sorted(staging.iterdir(), key=lambda p:p.name=='manifest.json'):
            child.rename(output / child.name)
    return meta
