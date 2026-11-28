"""Source-bound note review persistence alongside the existing OCR annotation store."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import threading

from .note_contracts import (NoteReviewError, RevisionConflict, ReviewRequest, ReviewState,
                             canonical, digest, json_value, progress, validate_packet, validate_update)


PAGE_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _safe(path, *, writing=False):
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise NoteReviewError('UNSAFE_PATH')
    if writing and any(p.name == 'raw' and p.parent.name == 'data' for p in (path, *path.parents)):
        raise NoteReviewError('UNSAFE_PATH')
    if path.exists():
        info = path.stat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise NoteReviewError('UNSAFE_PATH')
        if writing and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise NoteReviewError('UNSAFE_PATH')
    return path


def _bytes(value):
    return (canonical(value) + '\n').encode('utf-8')


class NoteReviewStore:
    def __init__(self, package: Path, output: Path):
        if '..' in package.parts or '..' in output.parts:
            raise NoteReviewError('UNSAFE_PATH')
        self.package = _safe(Path(os.path.abspath(package)))
        self.root = _safe(Path(os.path.abspath(output)), writing=True)
        if self.root.is_relative_to(self.package) or self.package.is_relative_to(self.root):
            raise NoteReviewError('SOURCE_OUTPUT_OVERLAP')
        self.manifest_bytes = _safe(self.package / 'manifest.json').read_bytes()
        self.manifest_hash = sha(self.manifest_bytes)
        self.manifest = json_value(self.manifest_bytes)
        if (not isinstance(self.manifest, dict) or type(self.manifest.get('page_count')) is not int or
                not isinstance(self.manifest.get('members'), list) or
                self.manifest.get('schema_version') != 'note-evaluation-draft-1.0' or
                self.manifest.get('training_eligible') is not False):
            raise NoteReviewError('INVALID_MEMBERSHIP')
        self.members = {}
        self.originals = {}
        for member in self.manifest['members']:
            pid = member['id']
            if type(pid) is not str or not PAGE_ID.fullmatch(pid) or pid in self.members:
                raise NoteReviewError('INVALID_MEMBERSHIP')
            self.members[pid] = deepcopy(member)
            self.originals[pid] = self._read_original(pid)
        if not self.members or self.manifest['page_count'] != len(self.members):
            raise NoteReviewError('INVALID_MEMBERSHIP')
        if len({p['image']['sha256'] for p in self.originals.values()}) != len(self.members):
            raise NoteReviewError('DUPLICATE_IMAGE')
        self.lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        identity = {'schema_version': 'note-review-workspace-1.0', 'package_manifest_sha256': self.manifest_hash,
                    'pages': {pid: self.members[pid]['artifacts']['annotation']['sha256'] for pid in self.members},
                    'purpose': 'evaluation_reference_preparation_only', 'training_eligible': False}
        self.identity = identity
        identity_path = _safe(self.root / 'workspace.json', writing=True)
        if identity_path.exists():
            if json_value(identity_path.read_bytes()) != identity:
                raise NoteReviewError('WORKSPACE_BINDING_MISMATCH')
        else:
            if list(self.root.iterdir()):
                raise NoteReviewError('UNRECOGNIZED_WORKSPACE')
            with identity_path.open('xb') as stream:
                stream.write(_bytes(identity))

    def _artifact(self, pid, key):
        value = self.members[pid]['artifacts'][key]
        relative = PurePosixPath(value['path'])
        if relative.is_absolute() or not relative.parts or '..' in relative.parts or '\\' in value['path']:
            raise NoteReviewError('UNSAFE_PATH')
        path = _safe(self.package / relative)
        content = path.read_bytes()
        if sha(content) != value['sha256']:
            raise NoteReviewError('SOURCE_CHANGED')
        return content

    def _read_original(self, pid):
        if sha(_safe(self.package / 'manifest.json').read_bytes()) != self.manifest_hash:
            raise NoteReviewError('SOURCE_CHANGED')
        packet = json_value(self._artifact(pid, 'annotation'))
        source = json_value(self._artifact(pid, 'source_record'))
        image = self._artifact(pid, 'image')
        from .server import image_info
        width, height, _ = image_info(image)
        if (packet['page_id'] != pid or sha(image) != packet['image']['sha256'] or
                (width, height) != (packet['image']['width'], packet['image']['height']) or
                digest(source) != packet['source']['source_record_sha256'] or
                packet['image']['path'] != self.members[pid]['artifacts']['image']['path'] or
                source['page_info']['image_path'] != packet['source']['filename'] or
                packet['source_relations'] != source.get('extra', {}).get('relation', [])):
            raise NoteReviewError('SOURCE_CHANGED')
        detections = source['layout_dets']
        if (len(detections) != len(packet['regions']) or
                {r['source_record_index'] for r in packet['regions']} != set(range(len(detections)))):
            raise NoteReviewError('SOURCE_COVERAGE')
        for region in packet['regions']:
            if type(region['source_record_index']) is not int:
                raise NoteReviewError('SOURCE_CHANGED')
            item = detections[region['source_record_index']]
            field = ('latex' if item['category_type'] == 'equation_isolated' and isinstance(item.get('latex'), str)
                     else 'text' if isinstance(item.get('text'), str)
                     else 'latex' if isinstance(item.get('latex'), str) else None)
            if (region['upstream_anno_id'] != item['anno_id'] or region['poly'] != item['poly'] or
                    region['source_category'] != item['category_type'] or
                    region['source_order'] != item.get('order') or region['source_ignore'] != item.get('ignore') or
                    region['source_text_field'] != field or region['source_text'] != (item[field] if field else None)):
                raise NoteReviewError('SOURCE_CHANGED')
        validate_packet(packet, packet)
        return packet

    def _directory(self, pid):
        if type(pid) is not str or not PAGE_ID.fullmatch(pid) or pid not in self.members:
            raise NoteReviewError('UNKNOWN_PAGE')
        _safe(self.root, writing=True)
        _safe(self.root / 'workspace.json', writing=True)
        identity = json_value((self.root / 'workspace.json').read_bytes())
        if identity != self.identity:
            raise NoteReviewError('WORKSPACE_BINDING_MISMATCH')
        return _safe(self.root / pid, writing=True)

    @contextmanager
    def transaction(self):
        """Serialize independent service/store instances as well as HTTP threads."""
        with self.lock:
            path = _safe(self.root / '.lock', writing=True)
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    def _state(self, pid):
        directory = self._directory(pid)
        original = self._read_original(pid)
        current = _safe(directory / 'current.json', writing=True)
        if current.exists():
            state = ReviewState.model_validate(json_value(current.read_bytes()))
            validate_packet(state.packet, original, self.split_catalog(pid))
            if (state.package_manifest_sha256 != self.manifest_hash or
                    state.original_annotation_sha256 != self.members[pid]['artifacts']['annotation']['sha256'] or
                    state.packet_sha256 != digest(state.packet) or state.revision < 1 or
                    state.last_operation_id is None or state.saved_at is None):
                raise NoteReviewError('STATE_BINDING_MISMATCH')
            history = _safe(directory / 'history' / (state.last_operation_id + '.json'), writing=True)
            record = json_value(history.read_bytes())
            if record['after'] != state.model_dump(mode='json'):
                raise NoteReviewError('STATE_HISTORY_MISMATCH')
            before = ReviewState.model_validate(record['before'])
            validate_packet(before.packet, original, self.split_catalog(pid))
            if (before.revision != state.revision - 1 or before.package_manifest_sha256 != self.manifest_hash or
                    before.original_annotation_sha256 != state.original_annotation_sha256):
                raise NoteReviewError('STATE_HISTORY_MISMATCH')
            validate_update(before.packet, state.packet)
            return state
        return ReviewState(package_manifest_sha256=self.manifest_hash,
                           original_annotation_sha256=self.members[pid]['artifacts']['annotation']['sha256'],
                           revision=0, last_operation_id=None, saved_at=None,
                           packet_sha256=digest(original), packet_canonical_json=canonical(original), packet=original)

    def get(self, pid):
        with self.transaction():
            return self._state(pid).model_dump(mode='json')

    def original(self, pid):
        with self.transaction():
            self._directory(pid)
            return deepcopy(self._read_original(pid))

    def split_catalog(self, pid):
        from .note_segmentation import publisher_catalog
        return publisher_catalog(self._read_original(pid), json_value(self._artifact(pid, 'source_record')))

    def image(self, pid):
        with self.transaction():
            self._directory(pid)
            content = self._artifact(pid, 'image')
            from .server import image_info
            return content, image_info(content)[2]

    def list_pages(self):
        with self.transaction():
            result = []
            for pid, member in self.members.items():
                state = self._state(pid)
                result.append(progress(state.packet) | {'revision': state.revision, 'subject': member['subject'],
                                                       'saved_at': state.saved_at})
            version = ('1.2' if any('split_count' in row for row in result) else
                       '1.1' if any('excluded_region_count' in row for row in result) else '1.0')
            return {'schema_version': 'note-review-progress-' + version, 'scope': 'configured_candidate_cohort',
                    'package_manifest_sha256': self.manifest_hash, 'page_count': len(result),
                    'completed_pages': sum(p['complete'] for p in result), 'verified_human_pages': 0,
                    'training_eligible': False, 'pages': result}

    def save(self, pid, request: ReviewRequest):
        with self.transaction():
            previous = self._state(pid)
            proposed = validate_packet(request.packet, self._read_original(pid), self.split_catalog(pid))
            if previous.last_operation_id == request.operation_id:
                if previous.packet == proposed and previous.revision == request.expected_revision + 1:
                    return previous.model_dump(mode='json')
                raise RevisionConflict('REVISION_CONFLICT')
            if request.expected_revision != previous.revision:
                raise RevisionConflict('REVISION_CONFLICT')
            validate_update(previous.packet, proposed)
            state = ReviewState(package_manifest_sha256=self.manifest_hash,
                                original_annotation_sha256=previous.original_annotation_sha256,
                                revision=previous.revision + 1, last_operation_id=request.operation_id,
                                saved_at=datetime.now(timezone.utc).isoformat(), packet_sha256=digest(proposed),
                                packet_canonical_json=canonical(proposed),
                                packet=proposed)
            directory = self._directory(pid)
            directory.mkdir(exist_ok=True)
            history = _safe(directory / 'history', writing=True)
            history.mkdir(exist_ok=True)
            event = _safe(history / (request.operation_id + '.json'), writing=True)
            if event.exists():
                raise RevisionConflict('OPERATION_ALREADY_STAGED')
            with event.open('xb') as stream:
                stream.write(_bytes({'before': previous.model_dump(mode='json'),
                                     'after': state.model_dump(mode='json')}))
                stream.flush()
                os.fsync(stream.fileno())
            target = _safe(directory / 'current.json', writing=True)
            fd, temp = tempfile.mkstemp(prefix='.current-', dir=directory)
            # Failed event/temp files remain for diagnosis; current is published only at replace.
            with os.fdopen(fd, 'wb') as stream:
                stream.write(_bytes(state.model_dump(mode='json')))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, target)
            return state.model_dump(mode='json')

    def export(self):
        with self.transaction():
            pages = [self._state(pid).model_dump(mode='json') for pid in self.members]
            version = ('1.2' if any(p['packet']['schema_version'] == 'note-evaluation-review-1.2' for p in pages) else
                       '1.1' if any(p['packet']['schema_version'] == 'note-evaluation-review-1.1' for p in pages) else '1.0')
            return {'schema_version': 'note-review-export-' + version, 'package_manifest_sha256': self.manifest_hash,
                    'purpose': 'evaluation_reference_preparation_only', 'training_eligible': False,
                    'verified_human_pages': 0, 'pages': pages}
