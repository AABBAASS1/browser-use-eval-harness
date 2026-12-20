"""FixtureServer itself: static file serving and the report round trip, with no browser
involved — these are plain HTTP requests against the local server fixtures/server.py starts."""

from __future__ import annotations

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
