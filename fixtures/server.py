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
from urllib.parse import parse_qs, urlsplit

FIXTURES_DIR = Path(__file__).parent
REPORT_PATH = '/__report__'


def _valid_fixture_ids() -> frozenset[str]:
	# Imported lazily (not at module scope): fixtures/__init__.py imports FixtureServer from this
	# module before FIXTURES_BY_ID exists, so a top-level `from fixtures import FIXTURES_BY_ID`
	# here would be a circular import. By the time any of this actually runs (a real request, or
	# a direct _record() call), the fixtures package has always finished importing.
	from fixtures import FIXTURES_BY_ID

	return frozenset(FIXTURES_BY_ID)


def _extract_fixture_param(path: str) -> str | None:
	"""The raw ?fixture=... value from a request path, or None if absent. Deliberately returns
	the untrusted value as-is — callers must validate it against _valid_fixture_ids() before
	using it as a dict key or (worse) a filesystem path component."""
	values = parse_qs(urlsplit(path).query).get('fixture')
	return values[0] if values else None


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

			def _reject(self, code: int) -> None:
				# Explicit Content-Length: 0 matters here: protocol_version is HTTP/1.1, so
				# connections are kept alive by default, and a response with no body and no
				# Content-Length leaves a client with no way to know the response has ended
				# without a hang.
				self.send_response(code)
				self.send_header('Content-Length', '0')
				self.end_headers()

			def do_GET(self) -> None:
				if self.path.startswith(REPORT_PATH):
					fixture = _extract_fixture_param(self.path)
					if fixture is None or fixture not in _valid_fixture_ids():
						self._reject(400)
						return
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
					self._reject(404)
					return
				# Drain any request body up front, before any rejection path, so a kept-alive
				# connection never has unread bytes left over to be misparsed as the start of
				# the next request.
				length = int(self.headers.get('Content-Length', '0'))
				raw = self.rfile.read(length) if length else b'{}'
				# This endpoint is the harness's trusted ground truth (verify/*.py treats whatever
				# lands here as fact), so it's worth a cheap check even though the server is
				# local-only: reject any POST whose Host header doesn't match the host:port this
				# server itself is bound to and listening on.
				if self.headers.get('Host') != f'{server.host}:{server.port}':
					self._reject(403)
					return
				fixture = _extract_fixture_param(self.path)
				if fixture is None or fixture not in _valid_fixture_ids():
					self._reject(400)
					return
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
		# Defense in depth: fixture becomes both a dict key and (when reports_dir is set) a
		# filesystem path component below. The HTTP handlers already validate it before calling
		# this, but _record() is also reachable directly (tests call it that way), so it must not
		# trust an unvalidated fixture id either — a traversal-style value here would otherwise be
		# an arbitrary-file-write primitive.
		if fixture not in _valid_fixture_ids():
			raise ValueError(f'unknown fixture id {fixture!r}; expected one of {sorted(_valid_fixture_ids())}')
		with self._lock:
			self._reports[fixture] = payload
		if self.reports_dir is not None:
			self.reports_dir.mkdir(parents=True, exist_ok=True)
			(self.reports_dir / f'{fixture}.json').write_text(json.dumps(payload, indent=2))
