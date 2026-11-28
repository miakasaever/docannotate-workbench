"""Loopback-only OCR transcription annotation service (stdlib HTTP server)."""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from .schemas.ocr import OCRPage

from .contracts import (AnnotationExport, AnnotationPage, build_annotation_page,
                        export_record, parse_annotation_page, sha256_bytes,
                        validate_annotation_update)

LOG = logging.getLogger(__name__)
MAX_BODY = 52 * 1024 * 1024
MAX_IMAGE_BYTES = 28 * 1024 * 1024
MAX_OCR_BYTES = 8 * 1024 * 1024
SAMPLE_ID = re.compile(r"^[0-9a-f]{32}$")
WEB = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/ocr/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


class InputError(ValueError):
    pass


class SaveConflict(InputError):
    def __init__(self, revision):
        self.revision = revision
        super().__init__('REVISION_CONFLICT')


def image_info(data: bytes) -> tuple[int, int, str]:
    """Read PNG/JPEG dimensions without decoding or mutating source pixels."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data) < 24 or data[12:16] != b"IHDR":
            raise InputError("invalid PNG header")
        width, height = struct.unpack(">II", data[16:24])
        mime = "image/png"
    elif data.startswith(b"\xff\xd8"):
        offset, width, height = 2, 0, 0
        while offset + 4 <= len(data):
            if data[offset] != 0xFF:
                offset += 1
                continue
            while offset < len(data) and data[offset] == 0xFF:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]
            offset += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if offset + 2 > len(data):
                break
            length = int.from_bytes(data[offset:offset + 2], "big")
            if length < 2 or offset + length > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if length < 7:
                    break
                height = int.from_bytes(data[offset + 3:offset + 5], "big")
                width = int.from_bytes(data[offset + 5:offset + 7], "big")
                break
            offset += length
        mime = "image/jpeg"
    else:
        raise InputError("only PNG and JPEG images are supported")
    if not (1 <= width <= 100_000 and 1 <= height <= 100_000 and width * height <= 500_000_000):
        raise InputError("invalid or excessive image dimensions")
    return width, height, mime


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _inside_raw(path: Path) -> bool:
    return any(parent.name == "raw" and parent.parent.name == "data" for parent in (path, *path.parents))


class AnnotationStore:
    def __init__(self, output: Path):
        lexical = Path(os.path.abspath(output))
        if ".." in output.parts or _inside_raw(lexical):
            raise ValueError("output must be a non-raw path without parent traversal")
        if any(part.is_symlink() for part in (lexical, *lexical.parents)):
            raise ValueError("output path aliases are not accepted")
        if lexical.exists() and not lexical.is_dir():
            raise ValueError("output path must be a directory")
        lexical.mkdir(parents=True, exist_ok=True)
        self.root = lexical.resolve(strict=True)
        if _inside_raw(self.root):
            raise ValueError("output cannot point into data/raw")
        self.samples = self.root / "samples"
        if self.samples.is_symlink():
            raise ValueError("sample output cannot be a symbolic link")
        self.samples.mkdir(exist_ok=True)
        if not self.samples.resolve().is_relative_to(self.root):
            raise ValueError("sample output must stay inside the configured output directory")
        self.lock = threading.RLock()

    @contextmanager
    def transaction(self):
        with self.lock:
            path = self.root / '.workbench.lock'
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    def _sample_dir(self, sample_id: str) -> Path:
        if not SAMPLE_ID.fullmatch(sample_id):
            raise InputError("invalid sample id")
        if self.samples.is_symlink() or not self.samples.resolve().is_relative_to(self.root):
            raise InputError("unsafe sample directory")
        path = self.samples / sample_id
        if path.is_symlink() or not path.resolve().is_relative_to(self.samples.resolve()):
            raise InputError("unsafe sample path")
        return path

    def _load(self, sample_id: str) -> AnnotationPage:
        directory = self._sample_dir(sample_id)
        record_path = directory / "annotation.json"
        image_path, ocr_path = directory / "source" / "image", directory / "source" / "ocr-page.json"
        for path in (directory, directory / "source", record_path, image_path, ocr_path):
            if path.is_symlink():
                raise InputError("unsafe stored sample")
        record = parse_annotation_page(record_path.read_bytes())
        image, ocr_raw = image_path.read_bytes(), ocr_path.read_bytes()
        if (record.sample_id != sample_id or sha256_bytes(image) != record.source_image_sha256
                or sha256_bytes(ocr_raw) != record.source_ocr_sha256):
            raise InputError("stored source binding mismatch")
        width, height, _ = image_info(image)
        if (width, height) != (record.width, record.height):
            raise InputError("stored image dimensions changed")
        ocr = OCRPage.model_validate_json(ocr_raw)
        rebuilt = build_annotation_page(record.source_image_name, image, record.source_ocr_name, ocr_raw,
            width, height, dataset_id=record.dataset_id, dataset_version=record.dataset_version,
            split=record.split, membership_sha256=record.membership_sha256)
        if rebuilt.sample_id != record.sample_id:
            raise InputError("stored sample identity does not match its exact source and dataset context")
        source_by_id = {span.id: span for span in ocr.spans}
        actual_source_ids = {region.source_span_id for region in record.regions if region.source_span_id is not None}
        if actual_source_ids != set(source_by_id):
            raise InputError("stored OCR source coverage changed")
        for region in record.regions:
            if region.source_span_id is None:
                continue
            span = source_by_id[region.source_span_id]
            expected_alternatives = tuple(candidate.text for candidate in span.candidates[1:])
            score_type = span.candidates[0].score_type if span.candidates else None
            if (region.suggestion_text, region.source_bbox, region.suggestion_confidence,
                    region.suggestion_score_type, region.alternatives) != (
                    span.text, span.bbox, span.confidence, score_type, expected_alternatives):
                raise InputError("stored OCR suggestion differs from its source")
        return record

    def list_samples(self) -> list[dict]:
        with self.lock:
            result = []
            for child in sorted(self.samples.iterdir()):
                if not SAMPLE_ID.fullmatch(child.name):
                    continue
                page = self._load(child.name)
                result.append({"sample_id": page.sample_id, "source_image_name": page.source_image_name,
                               "width": page.width, "height": page.height,
                               "region_count": len(page.regions), "confirmed_count": sum(r.status == "confirmed" for r in page.regions),
                               "bbox_pending_count": sum(r.bbox_review_status == "pending" for r in page.regions),
                               "bbox_reviewed_count": sum(r.bbox_review_status == "confirmed" for r in page.regions),
                               "ignored_count": sum(r.status == "ignored" for r in page.regions),
                               "complete": page.complete, "bbox_review_complete": page.bbox_review_complete,
                               "revision": page.revision})
            return result

    def list_datasets(self) -> list[dict]:
        """Summarize only the imported cohort; never infer full source membership."""
        with self.lock:
            pages = [self._load(item["sample_id"]) for item in self.list_samples()]
            cohorts: dict[tuple, list[AnnotationPage]] = {}
            for page in pages:
                key = (page.dataset_id, page.dataset_version, page.split, page.membership_sha256)
                cohorts.setdefault(key, []).append(page)
            result = []
            for key, members in sorted(cohorts.items(), key=lambda item: tuple(value or "" for value in item[0])):
                dataset_id, version, split, membership = key
                text_complete = sum(page.complete for page in members)
                bbox_complete = sum(page.bbox_review_complete for page in members)
                cohort_complete = bool(members) and text_complete == len(members) and bbox_complete == len(members)
                identity_complete = all(value is not None for value in key)
                result.append({
                    "dataset_id": dataset_id,
                    "dataset_version": version,
                    "split": split,
                    "membership_sha256": membership,
                    "identity_complete": identity_complete,
                    "scope": "currently_imported_samples",
                    "sample_count": len(members),
                    "text_complete_sample_count": text_complete,
                    "bbox_review_complete_sample_count": bbox_complete,
                    "text_complete": text_complete == len(members),
                    "bbox_review_complete": bbox_complete == len(members),
                    "completed": cohort_complete,
                })
            return result

    def get(self, sample_id: str) -> AnnotationPage:
        with self.lock:
            return self._load(sample_id)

    def image(self, sample_id: str) -> tuple[bytes, str]:
        with self.lock:
            page = self._load(sample_id)
            data = (self._sample_dir(sample_id) / "source" / "image").read_bytes()
            return data, image_info(data)[2]

    def import_pair(self, image_name: str, image: bytes, ocr_name: str, ocr_raw: bytes, *,
                    dataset_id: str | None = None, dataset_version: str | None = None,
                    split: str = "unknown", membership_sha256: str | None = None) -> AnnotationPage:
        if len(image) > MAX_IMAGE_BYTES or len(ocr_raw) > MAX_OCR_BYTES:
            raise InputError("source file exceeds size limit")
        width, height, _ = image_info(image)
        try:
            page = build_annotation_page(image_name, image, ocr_name, ocr_raw, width, height,
                dataset_id=dataset_id, dataset_version=dataset_version, split=split,
                membership_sha256=membership_sha256)
        except Exception as exc:
            raise InputError("OCRPage is invalid or does not match the image") from exc
        with self.transaction():
            directory = self._sample_dir(page.sample_id)
            if directory.exists():
                existing = self._load(page.sample_id)
                if existing.source_image_sha256 != page.source_image_sha256 or existing.source_ocr_sha256 != page.source_ocr_sha256:
                    raise InputError("sample identity collision")
                return existing
            temp_dir = Path(tempfile.mkdtemp(prefix=".import-", dir=self.samples))
            source = temp_dir / "source"
            source.mkdir()
            # Stage source bytes and annotation together before atomically
            # publishing the sample directory. Failed staging is retained
            # under a non-sample name for diagnosis.
            (source / "image").write_bytes(image)
            (source / "ocr-page.json").write_bytes(ocr_raw)
            (temp_dir / "annotation.json").write_bytes(_json_bytes(page.model_dump(mode="json")))
            os.replace(temp_dir, directory)
            return page

    def save(self, sample_id: str, proposed: AnnotationPage) -> AnnotationPage:
        with self.transaction():
            previous = self._load(sample_id)
            if proposed.revision != previous.revision + 1:
                raise SaveConflict(previous.revision)
            validate_annotation_update(previous, proposed)
            path = self._sample_dir(sample_id) / "annotation.json"
            fd, temp_name = tempfile.mkstemp(prefix=".annotation-", suffix=".tmp", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(_json_bytes(proposed.model_dump(mode="json")))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp_name, path)
            finally:
                if os.path.exists(temp_name):
                    os.unlink(temp_name)
            return proposed

    def export(self) -> AnnotationExport:
        with self.lock:
            records = tuple(export_record(self._load(item["sample_id"])) for item in self.list_samples())
            return AnnotationExport(records=records)


@dataclass
class ServerContext:
    store: AnnotationStore


def make_handler(store: AnnotationStore, note_store=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "document-annotation-workbench/0.1"
        context = ServerContext(store)

        def setup(self):
            self.request.settimeout(20)
            super().setup()

        def _local_host(self):
            port = self.server.server_port
            if self.headers.get_all('Host', []) not in ([f'127.0.0.1:{port}'], [f'localhost:{port}']):
                self._json(400, {'error':'INVALID_HOST'})
                return False
            return True

        def _send(self, status: int, data: bytes, content_type: str, headers: dict[str, str] | None = None):
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                # Browsers may cancel a superseded fetch while switching samples.
                # Treat that as a closed client instead of trying to send a second error response.
                return

        def _json(self, status: int, value, headers: dict[str, str] | None = None):
            self._send(status, _json_bytes(value), "application/json; charset=utf-8", headers)

        def _send_download(self, stream, content_type: str, filename: str):
            stream.seek(0, os.SEEK_END)
            length = stream.tell()
            stream.seek(0)
            try:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Content-Disposition", f"attachment; filename={filename}")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(stream, self.wfile, length=1024 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _body(self) -> bytes:
            lengths = self.headers.get_all('Content-Length', [])
            if (self.headers.get('Transfer-Encoding') or len(lengths) != 1
                    or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 9
                    or not 0 < int(lengths[0]) <= MAX_BODY):
                raise InputError("request body exceeds size limit")
            length = int(lengths[0])
            data = self.rfile.read(length)
            if len(data) != length:
                raise InputError('incomplete request body')
            return data

        def _same_origin(self):
            if self.headers.get_all('Origin',[]) != [f"http://{self.headers.get('Host', '')}"]:
                raise InputError("cross-origin requests are not allowed")
            if self.headers.get_content_type() != 'application/json':
                raise InputError('application/json required')

        def _page_json(self, page: AnnotationPage):
            return page.model_dump(mode="json") | {"image_url": f"/api/samples/{page.sample_id}/image"}

        def do_GET(self):
            if not self._local_host():
                return
            if note_store is not None:
                from .note_http import note_get
                if note_get(self, note_store):
                    return
            path = urlsplit(self.path).path
            try:
                if path in STATIC:
                    filename, mime = STATIC[path]
                    self._send(200, (WEB / filename).read_bytes(), mime)
                    return
                if path == "/api/samples":
                    self._json(200, {"samples": self.context.store.list_samples()})
                    return
                if path == "/api/datasets":
                    self._json(200, {"datasets": self.context.store.list_datasets()})
                    return
                if path == "/api/export":
                    payload = self.context.store.export().model_dump(mode="json")
                    self._json(200, payload, {"Content-Disposition": "attachment; filename=ocr-transcription-benchmark-candidate.json"})
                    return
                if path == "/api/export.zip":
                    payload = self.context.store.export()
                    with tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024, mode="w+b") as archive:
                        with self.context.store.lock, ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
                            bundle.writestr("manifest.json", _json_bytes(payload.model_dump(mode="json")))
                            for record in payload.records:
                                directory = self.context.store._sample_dir(record.sample_id)
                                for name in (record.source_image_path, record.source_ocr_path):
                                    relative = PurePosixPath(name).relative_to(PurePosixPath("samples") / record.sample_id)
                                    bundle.write(directory / relative, name)
                        self._send_download(archive, "application/zip", "ocr-transcription-benchmark-candidate.zip")
                    return
                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[:2] == ["api", "samples"] and parts[3] == "image":
                    data, mime = self.context.store.image(parts[2])
                    self._send(200, data, mime)
                    return
                if len(parts) == 3 and parts[:2] == ["api", "samples"]:
                    self._json(200, self._page_json(self.context.store.get(parts[2])))
                    return
                self._json(404, {"error": "NOT_FOUND"})
            except FileNotFoundError:
                self._json(404, {"error": "NOT_FOUND"})
            except Exception as exc:
                LOG.info("read request rejected: %s", type(exc).__name__)
                self._json(400, {"error": "INVALID_OR_UNAVAILABLE_SAMPLE"})

        def do_POST(self):
            if not self._local_host():
                return
            if note_store is not None:
                from .note_http import note_post
                if note_post(self, note_store):
                    return
            if urlsplit(self.path).path != "/api/samples/import":
                self._json(404, {"error": "NOT_FOUND"})
                return
            try:
                self._same_origin()
                value = json.loads(self._body().decode("utf-8"))
                if not isinstance(value, dict) or set(value) != {"image_name", "image_base64", "ocr_name", "ocr_base64",
                                                                "dataset_id", "dataset_version", "split", "membership_sha256"}:
                    raise InputError("import request has unexpected fields")
                image_name, ocr_name = value["image_name"], value["ocr_name"]
                if not isinstance(image_name, str) or not image_name or len(image_name) > 255 or not isinstance(ocr_name, str) or not ocr_name or len(ocr_name) > 255:
                    raise InputError("invalid source filename")
                image = base64.b64decode(value["image_base64"], validate=True)
                ocr_raw = base64.b64decode(value["ocr_base64"], validate=True)
                page = self.context.store.import_pair(image_name, image, ocr_name, ocr_raw,
                    dataset_id=value["dataset_id"], dataset_version=value["dataset_version"],
                    split=value["split"], membership_sha256=value["membership_sha256"])
                self._json(201, self._page_json(page))
            except Exception as exc:
                LOG.info("sample import rejected: %s", type(exc).__name__)
                self._json(400, {"error": "IMPORT_REJECTED", "message": "Image, OCRPage, source hash, or dimensions failed validation."})

        def do_PUT(self):
            if not self._local_host():
                return
            if note_store is not None:
                from .note_http import note_put
                if note_put(self, note_store):
                    return
            try:
                self._same_origin()
                parts = urlsplit(self.path).path.strip("/").split("/")
                if len(parts) != 3 or parts[:2] != ["api", "samples"]:
                    self._json(404, {"error": "NOT_FOUND"})
                    return
                raw = json.loads(self._body().decode("utf-8"))
                if isinstance(raw, dict):
                    raw.pop("image_url", None)
                proposed = AnnotationPage.model_validate(raw)
                saved = self.context.store.save(parts[2], proposed)
                self._json(200, self._page_json(saved))
            except SaveConflict as exc:
                self._json(409, {'error':'REVISION_CONFLICT','current_revision':exc.revision})
            except Exception as exc:
                LOG.info("annotation save rejected: %s", type(exc).__name__)
                self._json(400, {"error": "ANNOTATION_REJECTED", "message": "Annotation schema, source binding, or action history failed validation."})

        def log_message(self, format, *args):
            LOG.info("http %s", format % args)

    return Handler


def _read_demo(image_path: Path, ocr_path: Path, store: AnnotationStore, *, dataset_id=None,
               dataset_version=None, split="unknown", membership_sha256=None) -> AnnotationPage:
    image_path, ocr_path = image_path.resolve(strict=True), ocr_path.resolve(strict=True)
    image = image_path.read_bytes()
    return store.import_pair(image_path.name, image, ocr_path.name, ocr_path.read_bytes(),
        dataset_id=dataset_id, dataset_version=dataset_version, split=split,
        membership_sha256=membership_sha256)


def serve(output: Path, host: str = "127.0.0.1", port: int = 8765,
          demo_image: Path | None = None, demo_ocr: Path | None = None, *,
          dataset_id: str | None = None, dataset_version: str | None = None,
          split: str = "unknown", membership_sha256: str | None = None,
          notes_package: Path | None = None, notes_output: Path | None = None) -> None:
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("annotation site only binds to a loopback address")
    if (demo_image is None) != (demo_ocr is None):
        raise ValueError("--demo-image and --demo-ocr must be supplied together")
    notes = None
    if notes_output is not None and notes_package is None:
        raise ValueError("--notes-output-dir requires --notes-package")
    if notes_package is not None:
        from .note_store import NoteReviewStore
        outer, package = Path(os.path.abspath(output)), Path(os.path.abspath(notes_package))
        if outer.is_relative_to(package) or package.is_relative_to(outer):
            raise ValueError("annotation output must not overlap the note source package")
        notes = NoteReviewStore(notes_package, notes_output or output / 'note-reviews')
    store = AnnotationStore(output)
    if demo_image is not None:
        sample = _read_demo(demo_image, demo_ocr, store, dataset_id=dataset_id,
            dataset_version=dataset_version, split=split, membership_sha256=membership_sha256)
        LOG.info("loaded demo sample %s (%d OCR regions)", sample.sample_id, len(sample.regions))
    server = ThreadingHTTPServer((host, port), make_handler(store, notes))
    server.daemon_threads = True
    LOG.info("OCR annotation site listening at http://%s:%s/", host, server.server_port)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        LOG.info("stopping OCR annotation site")
    finally:
        server.server_close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Start a local OCR transcription annotation website")
    parser.add_argument("--output-dir", type=Path, required=True, help="New annotation data location; never the source dataset")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo-image", type=Path)
    parser.add_argument("--demo-ocr", type=Path)
    parser.add_argument("--dataset-id")
    parser.add_argument("--dataset-version")
    parser.add_argument("--split", choices=("train", "validation", "test", "development", "synthetic", "unknown"), default="unknown")
    parser.add_argument("--membership-sha256", help="Optional source membership manifest digest")
    parser.add_argument("--notes-package", type=Path, help="Read-only note candidate package containing manifest.json")
    parser.add_argument("--notes-output-dir", type=Path, help="Separate note review workspace; default OUTPUT/note-reviews")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        serve(args.output_dir, args.host, args.port, args.demo_image, args.demo_ocr,
              dataset_id=args.dataset_id, dataset_version=args.dataset_version,
              split=args.split, membership_sha256=args.membership_sha256,
              notes_package=args.notes_package, notes_output=args.notes_output_dir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
