"""FixtureServer itself: static file serving and the report round trip, with no browser
involved — these are plain HTTP requests against the local server fixtures/server.py starts."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

import pytest

from fixtures import FixtureServer


@pytest.fixture
def server():
	with FixtureServer() as s:
		yield s


def test_serves_a_fixture_file(server):
	with urllib.request.urlopen(server.url('form.html')) as response:
		assert response.status == 200
		body = response.read().decode()
	assert '<html' in body
	assert 'contact-form' in body


def test_unknown_path_is_404(server):
	with pytest.raises(urllib.error.HTTPError) as exc_info:
		urllib.request.urlopen(server.url('does-not-exist.html'))
	assert exc_info.value.code == 404


def test_report_round_trip(server):
	assert server.report('form') is None
	payload = {'submitted': True, 'name_matches': True, 'email_matches': True}
	request = urllib.request.Request(
		server.url('__report__') + '?fixture=form',
		data=json.dumps(payload).encode(),
		headers={'Content-Type': 'application/json'},
		method='POST',
	)
	with urllib.request.urlopen(request) as response:
		assert response.status == 200
	assert server.report('form') == payload


def test_reset_reports_clears_only_the_named_fixture(server):
	server._record('form', {'a': 1})
	server._record('modal', {'b': 2})
	server.reset_reports('form')
	assert server.report('form') is None
	assert server.report('modal') == {'b': 2}


# --- Security regression tests -------------------------------------------------------------
#
# fixture= is attacker-controlled (it comes straight off the request) and, pre-fix, flowed
# unvalidated into _record() as both a dict key and a filesystem path component
# (reports_dir / f'{fixture}.json'). A traversal-style value there is an arbitrary-file-write
# primitive whenever FixtureServer(reports_dir=...) is used. These tests prove the fix: the
# fixture param is validated against the known FIXTURES_BY_ID set on every path that accepts it.


def test_get_report_with_unknown_fixture_id_is_rejected(server):
	with pytest.raises(urllib.error.HTTPError) as exc_info:
		urllib.request.urlopen(server.url('__report__') + '?fixture=../../../../tmp/evil')
	assert exc_info.value.code == 400


def test_post_report_with_path_traversal_fixture_id_is_rejected(server, tmp_path):
	traversal_server = FixtureServer(reports_dir=tmp_path / 'reports')
	traversal_server.start()
	try:
		payload = {'pwned': True}
		request = urllib.request.Request(
			traversal_server.url('__report__') + '?fixture=../../../../tmp/evil',
			data=json.dumps(payload).encode(),
			headers={'Content-Type': 'application/json'},
			method='POST',
		)
		with pytest.raises(urllib.error.HTTPError) as exc_info:
			urllib.request.urlopen(request)
		assert exc_info.value.code == 400
		# no file written anywhere, inside or outside the reports dir
		assert not (tmp_path / 'reports').exists()
		assert not list(tmp_path.rglob('evil*'))
	finally:
		traversal_server.stop()


def test_post_report_with_unknown_fixture_id_is_rejected(server):
	payload = {'a': 1}
	request = urllib.request.Request(
		server.url('__report__') + '?fixture=not-a-real-fixture',
		data=json.dumps(payload).encode(),
		headers={'Content-Type': 'application/json'},
		method='POST',
	)
	with pytest.raises(urllib.error.HTTPError) as exc_info:
		urllib.request.urlopen(request)
	assert exc_info.value.code == 400
	assert server.report('not-a-real-fixture') is None


def test_record_itself_rejects_an_unknown_fixture_id(server):
	# defense in depth: _record() validates even when called directly, not only via the HTTP
	# handlers that call it.
	with pytest.raises(ValueError):
		server._record('../../../../tmp/evil', {'pwned': True})


def test_post_report_with_mismatched_host_header_is_rejected(server):
	conn = http.client.HTTPConnection(server.host, server.port)
	try:
		body = json.dumps({'a': 1}).encode()
		conn.putrequest('POST', '/__report__?fixture=form', skip_host=True)
		conn.putheader('Host', 'evil.example.com')
		conn.putheader('Content-Type', 'application/json')
		conn.putheader('Content-Length', str(len(body)))
		conn.endheaders()
		conn.send(body)
		response = conn.getresponse()
		assert response.status == 403
		response.read()
	finally:
		conn.close()
	assert server.report('form') is None


def test_post_report_with_matching_host_header_still_works(server):
	# the happy path must keep working: a normal client sends Host: <bound host>:<port>, which
	# is exactly what urllib.request (used by every other test here) sends.
	payload = {'submitted': True}
	request = urllib.request.Request(
		server.url('__report__') + '?fixture=form',
		data=json.dumps(payload).encode(),
		headers={'Content-Type': 'application/json'},
		method='POST',
	)
	with urllib.request.urlopen(request) as response:
		assert response.status == 200
	assert server.report('form') == payload
