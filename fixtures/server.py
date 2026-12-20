"""A trivial local static server for the fixtures in this directory.

Why a server and not plain file:// URLs: each fixture's own JavaScript, once it decides (by
inspecting its own DOM) that the agent completed the task, POSTs a small JSON "report" back to
this server. That report is what verify/*.py reads — it never re-renders the page or asks an LLM.
Browsers refuse fetch() POSTs from a file:// origin in some configurations, and file:// has no
origin to scope the report to, so a same-origin http://127.0.0.1 server is the simplest thing that
reliably works for every fixture and every browser the agent might run in. There is no live
internet traffic here: this process binds 127.0.0.1 only and serves nothing but the files in this
directory.

Reports are written to <reports_dir>/<fixture>.json as they arrive, and also kept in memory. A
fresh FixtureServer (or reset_reports()) clears old reports so a run never reads a stale one left
over from a previous fixture or a previous eval.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

FIXTURES_DIR = Path(__file__).parent
REPORT_PATH = '/__report__'


class FixtureServer:
	"""A static file server over fixtures/, plus a POST/GET JSON report endpoint for fixture JS.

	Usage:
		server = FixtureServer()
		server.start()
		url = server.url('form.html')          # -> 'http://127.0.0.1:PORT/form.html'
		...                                     # run the agent against `url`
		report = server.report('form')          # -> dict | None, whatever the fixture's JS posted
		server.stop()
	"""

	def __init__(self, host: str = '127.0.0.1', port: int = 0, reports_dir: Path | None = None):
		self.host, self.requested_port = host, port
		self.reports_dir = reports_dir
		self._reports: dict[str, Any] = {}
		self._lock = threading.Lock()
		self._httpd: ThreadingHTTPServer | None = None
		self._thread: threading.Thread | None = None

	def start(self) -> None:
		if self._httpd is not None:
			return
		server = self

		class Handler(BaseHTTPRequestHandler):
			protocol_version = 'HTTP/1.1'

			def log_message(self, format: str, *args: Any) -> None:
				pass  # silence the default access log; `make eval` output should stay clean

			def do_GET(self) -> None:
				if self.path.startswith(REPORT_PATH):
					fixture = self.path.split('fixture=', 1)[-1] if 'fixture=' in self.path else ''
					body = json.dumps(server._reports.get(fixture)).encode()
					self.send_response(200)
					self.send_header('Content-Type', 'application/json')
					self.send_header('Content-Length', str(len(body)))
					self.end_headers()
					self.wfile.write(body)
					return
				self._serve_file()

			def do_POST(self) -> None:
				if not self.path.startswith(REPORT_PATH):
					self.send_response(404)
					self.end_headers()
					return
				fixture = self.path.split('fixture=', 1)[-1] if 'fixture=' in self.path else ''
				length = int(self.headers.get('Content-Length', '0'))
				raw = self.rfile.read(length) if length else b'{}'
				try:
					payload = json.loads(raw.decode() or '{}')
				except json.JSONDecodeError:
					payload = {'_error': 'invalid JSON from fixture', 'raw': raw.decode(errors='replace')}
				server._record(fixture, payload)
				body = b'{"ok": true}'
				self.send_response(200)
				self.send_header('Content-Type', 'application/json')
				self.send_header('Content-Length', str(len(body)))
				self.end_headers()
				self.wfile.write(body)

			def _serve_file(self) -> None:
				rel = self.path.lstrip('/').split('?', 1)[0] or 'index.html'
				path = (FIXTURES_DIR / rel).resolve()
				if FIXTURES_DIR.resolve() not in path.parents and path != FIXTURES_DIR.resolve():
					self.send_response(404)
					self.end_headers()
					return
				if not path.is_file():
					self.send_response(404)
					self.end_headers()
					return
				data = path.read_bytes()
				self.send_response(200)
				content_type = 'text/html' if path.suffix == '.html' else 'text/plain'
				self.send_header('Content-Type', f'{content_type}; charset=utf-8')
				self.send_header('Content-Length', str(len(data)))
				self.end_headers()
				self.wfile.write(data)

		self._httpd = ThreadingHTTPServer((self.host, self.requested_port), Handler)
		self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
		self._thread.start()

	def stop(self) -> None:
		if self._httpd is not None:
			self._httpd.shutdown()
			self._httpd.server_close()
			self._httpd = None
		if self._thread is not None:
			self._thread.join(timeout=5)
			self._thread = None

	def __enter__(self) -> Self:
		self.start()
		return self

	def __exit__(self, *exc: object) -> None:
		self.stop()

	@property
	def port(self) -> int:
		assert self._httpd is not None, 'server is not started'
		return self._httpd.server_address[1]

	def url(self, fixture_file: str) -> str:
		return f'http://{self.host}:{self.port}/{fixture_file}'

	def reset_reports(self, fixture: str | None = None) -> None:
		with self._lock:
			if fixture is None:
				self._reports.clear()
			else:
				self._reports.pop(fixture, None)

	def report(self, fixture: str) -> dict[str, Any] | None:
		with self._lock:
			return self._reports.get(fixture)

	def _record(self, fixture: str, payload: dict[str, Any]) -> None:
		with self._lock:
			self._reports[fixture] = payload
		if self.reports_dir is not None:
			self.reports_dir.mkdir(parents=True, exist_ok=True)
			(self.reports_dir / f'{fixture}.json').write_text(json.dumps(payload, indent=2))
