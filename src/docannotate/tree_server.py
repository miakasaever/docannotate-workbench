"""Loopback document hierarchy review, reusing the existing generic JS saver."""
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlsplit,unquote
import argparse,json,logging
from pydantic import ValidationError
from .tree_store import TreeReviewStore
from .tree_contracts import ReviewError,Conflict,Request,json_value,canonical,progress
WEB=Path(__file__).with_name('web')
ASSETS={'/':('tree-index.html','text/html; charset=utf-8'),'/tree.js':('tree-app.js','text/javascript; charset=utf-8'),'/tree.css':('tree-styles.css','text/css; charset=utf-8'),'/core.js':('review-core.js','text/javascript; charset=utf-8')}
def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def send(self,status,raw,kind='application/json; charset=utf-8',attachment=None):
            self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            if attachment:self.send_header('Content-Disposition','attachment; filename="'+attachment+'"')
            try:
                self.end_headers();self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):
                # A disconnected client does not undo an already committed save.
                self.close_connection=True
        def result(self,status,value,attachment=None):self.send(status,(canonical(value)+'\n').encode(),attachment=attachment)
        def origin(self,writing=False):
            host=self.headers.get('Host');port=self.server.server_port
            if host not in [f'127.0.0.1:{port}',f'localhost:{port}']:raise ReviewError('INVALID_HOST')
            if writing and self.headers.get('Origin')!='http://'+host:raise ReviewError('CROSS_ORIGIN')
        def error(self,e):
            code=409 if isinstance(e,Conflict) else 400 if isinstance(e,(ReviewError,ValidationError,ValueError,KeyError,TypeError)) else 500
            value=dict(error=str(e) if isinstance(e,ReviewError) else 'INVALID_REQUEST' if code==400 else 'WRITE_OR_SOURCE_FAILURE')
            if isinstance(e,ValidationError):value['fields']=[dict(location=x['loc'],message=x['msg']) for x in e.errors(include_input=False,include_url=False)[:12]]
            self.result(code,value)
        def do_GET(self):
            try:
                self.origin();path=urlsplit(self.path).path
                if path in ASSETS:
                    filename,mime=ASSETS[path];return self.send(200,(WEB/filename).read_bytes(),mime)
                if path=='/health':return self.result(200,dict(status='ok',service='hierarchy-review-1.0',documents=len(store.members),priority_documents=sum(m['priority'] for m in store.members.values())))
                if path=='/api/queue':return self.result(200,store.queue())
                if path=='/api/export':return self.result(200,store.export(),'hierarchy-review-candidates.json')
                parts=path.strip('/').split('/')
                if len(parts)>=3 and parts[:2]==['api','documents']:
                    id=unquote(parts[2])
                    if len(parts)==3:return self.result(200,dict(state=store.get(id),source=store.source(id)))
                    if len(parts)==4 and parts[3]=='previous':return self.result(200,dict(packet=store.previous(id)))
                    if len(parts)==4 and parts[3]=='state':return self.result(200,store.get(id))
                    if len(parts)==5 and parts[3]=='images' and parts[4].isdigit():
                        data, mime = store.image_file(id, int(parts[4]))
                        return self.send(200, data, mime)
                    if len(parts)==4 and parts[3]=='download':return self.result(200,store.get(id),id+'.hierarchy-review.json')
                self.result(404,dict(error='NOT_FOUND'))
            except (ReviewError,ValidationError,OSError,ValueError,KeyError,TypeError) as e:self.error(e)
        def do_PUT(self):
            try:
                self.origin(True);parts=urlsplit(self.path).path.strip('/').split('/')
                if len(parts)!=3 or parts[:2]!=['api','documents']:return self.result(404,dict(error='NOT_FOUND'))
                length=self.headers.get('Content-Length','')
                if self.headers.get('Transfer-Encoding') or not length.isdecimal() or not 0<int(length)<=8*1024*1024:raise ReviewError('INVALID_BODY')
                raw=self.rfile.read(int(length))
                if len(raw)!=int(length):raise ReviewError('INVALID_BODY')
                value=Request.model_validate(json_value(raw));self.result(200,store.save(unquote(parts[2]),value))
            except (ReviewError,ValidationError,OSError,ValueError,KeyError,TypeError) as e:self.error(e)
    return Handler

def main():
    p=argparse.ArgumentParser();p.add_argument('--package',type=Path,required=True);p.add_argument('--workspace',type=Path,required=True);p.add_argument('--port',type=int,default=8779);a=p.parse_args();store=TreeReviewStore(a.package,a.workspace);server=ThreadingHTTPServer(('127.0.0.1',a.port),make_handler(store));server.daemon_threads=True;print(f'Hierarchy review: http://127.0.0.1:{server.server_port}/',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
