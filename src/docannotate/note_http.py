"""Optional note-review routes served by the existing loopback annotation handler."""
from html import escape
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from .note_contracts import NoteReviewError, ReviewRequest, RevisionConflict, json_value, validate_packet

WEB = Path(__file__).with_name('web')
ASSETS = {'/notes/disposition.js': ('notes-disposition.js', 'text/javascript; charset=utf-8'),
          '/notes/segmentation.js': ('notes-segmentation.js', 'text/javascript; charset=utf-8'),
          '/notes/split-ui.js': ('notes-split-ui.js', 'text/javascript; charset=utf-8'),
          '/notes/core.js': ('review-core.js', 'text/javascript; charset=utf-8'),
          '/notes/editor.js': ('notes-editor.js', 'text/javascript; charset=utf-8'),
          '/notes/app.js': ('notes-app.js', 'text/javascript; charset=utf-8'),
          '/notes/styles.css': ('notes-styles.css', 'text/css; charset=utf-8')}


def _origin(handler, *, writing=False):
    port = handler.server.server_port
    host = handler.headers.get('Host')
    if host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
        raise NoteReviewError('INVALID_HOST')
    if writing and handler.headers.get('Origin') != 'http://' + host:
        raise NoteReviewError('CROSS_ORIGIN')


def _json_script(value):
    return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def render_page(store, pid):
    state = store.get(pid)
    original = store.original(pid)
    template = (WEB / 'notes-index.html').read_text(encoding='utf-8')
    values = {'PAGE_TITLE': escape(pid), 'ORIGINAL_PACKET': _json_script(original),
              'CURRENT_STATE': _json_script(state), 'IMAGE_WIDTH': str(original['image']['width']),
              'IMAGE_HEIGHT': str(original['image']['height']),
              'SOURCE_IMAGE_URL': '/api/notes/pages/' + pid + '/image',
              'SPLIT_CATALOG': _json_script(store.split_catalog(pid))}
    # Substitute only original template tokens, never tokens appearing inside source text.
    return re.sub(r'\{\{([A-Z_]+)\}\}', lambda match: values[match[1]], template).encode('utf-8')


def _error(handler, exc, *, write=False):
    if isinstance(exc, RevisionConflict):
        handler._json(409, {'error': str(exc)})
    elif isinstance(exc, NoteReviewError):
        handler._json(404 if str(exc) == 'UNKNOWN_PAGE' else 400, {'error': str(exc)})
    elif isinstance(exc, OSError):
        handler._json(500, {'error': 'WRITE_FAILED' if write else 'SOURCE_UNAVAILABLE'})
    else:
        handler._json(400, {'error': 'INVALID_REQUEST'})


def note_get(handler, store):
    path = urlsplit(handler.path).path
    if path != '/' and not path.startswith(('/notes/', '/api/notes/')):
        return False
    try:
        _origin(handler)
        if path == '/':
            handler._send(303, b'', 'text/plain', {'Location': '/notes/'})
        elif path == '/notes/':
            first = next(iter(store.members))
            handler._send(303, b'', 'text/plain', {'Location': '/notes/pages/' + first})
        elif path in ASSETS:
            filename, mime = ASSETS[path]
            handler._send(200, (WEB / filename).read_bytes(), mime)
        elif path == '/api/notes/pages':
            handler._json(200, store.list_pages())
        elif path == '/api/notes/export':
            handler._json(200, store.export(), {'Content-Disposition': 'attachment; filename=note-review-candidates.json'})
        else:
            parts = path.strip('/').split('/')
            if len(parts) == 3 and parts[:2] == ['notes', 'pages']:
                handler._send(200, render_page(store, parts[2]), 'text/html; charset=utf-8')
            elif len(parts) == 4 and parts[:3] == ['api', 'notes', 'pages']:
                handler._json(200, store.get(parts[3]))
            elif len(parts) == 5 and parts[:3] == ['api', 'notes', 'pages'] and parts[4] == 'image':
                content, mime = store.image(parts[3])
                handler._send(200, content, mime)
            elif len(parts) == 5 and parts[:3] == ['api', 'notes', 'pages'] and parts[4] == 'download':
                state = store.get(parts[3])
                query = parse_qs(urlsplit(handler.path).query)
                if query != {'revision': [str(state['revision'])]}:
                    raise RevisionConflict('REVISION_CONFLICT')
                handler._json(200, state['packet'], {'Content-Disposition': f'attachment; filename={parts[3]}.review.json'})
            else:
                handler._json(404, {'error': 'NOT_FOUND'})
    except (NoteReviewError, ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        _error(handler, exc)
    return True


def note_put(handler, store):
    path = urlsplit(handler.path).path
    if not path.startswith('/api/notes/'):
        return False
    try:
        _origin(handler, writing=True)
        parts = path.strip('/').split('/')
        if len(parts) != 4 or parts[:3] != ['api', 'notes', 'pages']:
            handler._json(404, {'error': 'NOT_FOUND'})
            return True
        length = handler.headers.get('Content-Length', '')
        if handler.headers.get('Transfer-Encoding') or not length.isdigit() or not 0 < int(length) <= 8 * 1024 * 1024:
            raise NoteReviewError('INVALID_BODY')
        raw = handler.rfile.read(int(length))
        if len(raw) != int(length):
            raise NoteReviewError('INVALID_BODY')
        request = ReviewRequest.model_validate(json_value(raw))
        handler._json(200, store.save(parts[3], request))
    except (NoteReviewError, ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        _error(handler, exc, write=True)
    return True


def note_post(handler, store):
    path = urlsplit(handler.path).path
    if not path.startswith('/api/notes/'):
        return False
    try:
        _origin(handler, writing=True)
        parts = path.strip('/').split('/')
        if len(parts) != 5 or parts[:3] != ['api', 'notes', 'pages'] or parts[4] != 'validate':
            handler._json(404, {'error': 'NOT_FOUND'})
            return True
        length = handler.headers.get('Content-Length', '')
        if handler.headers.get('Transfer-Encoding') or not length.isdigit() or not 0 < int(length) <= 8 * 1024 * 1024:
            raise NoteReviewError('INVALID_BODY')
        value = json_value(handler.rfile.read(int(length)))
        if type(value) is not dict or set(value) != {'packet'}:
            raise NoteReviewError('INVALID_FIELDS')
        validate_packet(value['packet'], store.original(parts[3]), store.split_catalog(parts[3]))
        handler._json(200, {'valid': True})
    except (NoteReviewError, ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        _error(handler, exc)
    return True
