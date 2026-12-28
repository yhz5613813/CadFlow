"""Loopback-only workbench. Hosts an explicitly trusted Python Project, never uploaded code."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from .demo import linear_stage


class _Handler(BaseHTTPRequestHandler):
    def _reply(self, body, content_type='application/json', status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _local(self):
        port = self.server.server_port
        host = self.headers.get('Host')
        return host in (f'127.0.0.1:{port}', f'localhost:{port}') and self.headers.get(
            'Origin', f'http://{host}') == f'http://{host}'

    def do_GET(self):
        if not self._local():
            return self.send_error(403)
        project = self.server.project
        if self.path == '/panel/schema':
            from .panel import Panel
            project = Panel()
        if self.path in ('/schema', '/panel/schema'):
            return self._reply({'project': project.name, 'parameters': {
                k: asdict(v) for k, v in project.parameters.items()}})
        files = {'/': ('index.html', 'text/html; charset=utf-8'),
                 '/panel': ('panel.html', 'text/html; charset=utf-8'),
                 '/panel.js': ('panel.js', 'text/javascript; charset=utf-8'),
                 '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                 '/view.js': ('view.js', 'text/javascript; charset=utf-8'),
                 '/studio.css': ('studio.css', 'text/css')}
        if self.path not in files:
            return self.send_error(404)
        filename, mime = files[self.path]
        return self._reply(Path(__file__).with_name(filename).read_bytes(), mime)

    def do_POST(self):
        if not self._local():
            return self.send_error(403)
        project = self.server.project
        if self.path in ('/panel/run', '/panel/export'):
            from .panel import Panel
            project = Panel()
        elif self.path not in ('/run', '/export'):
            return self.send_error(404)
        if self.headers.get_content_type() != 'application/json':
            return self.send_error(415)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 65536:
                return self.send_error(413)
            values = json.loads(self.rfile.read(size))
            if not isinstance(values, dict):
                raise ValueError('Expected a parameter object')
            if self.path.endswith('/run'):
                report = project.run(values, preview=True)
                return self._reply(report)
            with TemporaryDirectory() as tmp:
                out = Path(tmp) / 'result'
                report = project.run(values, export=out)
                if report['revision'] != self.headers.get('If-Match'):
                    return self._reply({'error': 'Design changed. Rebuild first.'}, status=409)
                buffer = BytesIO()
                with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
                    for item in sorted(out.iterdir()):
                        archive.write(item, item.name)
                return self._reply(buffer.getvalue(), 'application/zip')
        except (ValueError, RuntimeError, OverflowError, ArithmeticError) as exc:
            return self._reply({'error': str(exc)}, status=422)


def server(project, port=8765):
    httpd = HTTPServer(('127.0.0.1', port), _Handler)
    httpd.project = project
    return httpd


def serve(project, port=8765):
    with server(project, port) as httpd:
        print(f'CadFlow Studio: http://127.0.0.1:{httpd.server_port}/', flush=True)
        httpd.serve_forever()


def main():
    parser = argparse.ArgumentParser(description='CadFlow local linear-stage workbench')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--kinematic', action='store_true', help='start without MuJoCo')
    parser.add_argument('--input', type=Path, help='parameter values as JSON')
    parser.add_argument('--out', type=Path, help='run once and export into a new directory')
    args = parser.parse_args()
    project = linear_stage(powered=not args.kinematic)
    if args.out:
        values = json.loads(args.input.read_text(encoding='utf8')) if args.input else {}
        report = project.run(values, export=args.out)
        print(json.dumps({'revision': report['revision'], 'ok': report['ok'],
                          'report': str(args.out / 'report.json')}))
        return 0 if report['ok'] else 1
    if args.input:
        parser.error('--input requires --out')
    serve(project, args.port)
