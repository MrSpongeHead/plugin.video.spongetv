# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 1: the network helper's retries, waits and errors, without a network."""

import pytest
import requests

from resources.lib.http import Http, HttpError


class Reply:
    def __init__(self, status, body=b'{"ok": true}', headers=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}

    def json(self):
        import json
        return json.loads(self.content)


class Session:
    """Answers each request with the next of `script`: a Reply, or an exception to raise."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []
        self.headers = {}

    def _next(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, **kwargs):
        return self._next(method="GET", url=url, **kwargs)

    def request(self, method, url, **kwargs):
        return self._next(method=method, url=url, **kwargs)


def make(*script, retries=2):
    waits = []
    http = Http("SpongeTV/test", timeout=7, retries=retries, sleep=waits.append)
    http.session = Session(*script)
    return http, waits


def test_get_json_plain():
    http, waits = make(Reply(200))
    assert http.get_json("https://x/a", params={"q": 1}, headers={"H": "v"}) == {"ok": True}
    call = http.session.calls[0]
    assert (call["url"], call["params"], call["headers"], call["timeout"]) == ("https://x/a", {"q": 1}, {"H": "v"}, 7)
    assert waits == []


def test_get_json_retries_network_errors_then_gives_up():
    http, waits = make(requests.ConnectionError("down"), Reply(200))
    assert http.get_json("https://x/a") == {"ok": True}
    assert waits == [2]
    http, waits = make(*[requests.Timeout("slow")] * 3)
    with pytest.raises(HttpError) as raised:
        http.get_json("https://x/a")
    assert raised.value.status is None and "Network error" in str(raised.value)
    assert waits == [2, 4]                                    # waits twice as long each time


def test_get_json_429_honours_retry_after_up_to_a_limit():
    http, waits = make(Reply(429, headers={"Retry-After": "3"}), Reply(200))
    assert http.get_json("https://x/a") == {"ok": True}
    assert waits == [3]
    http, waits = make(Reply(429, headers={"Retry-After": "600"}), Reply(200))
    http.get_json("https://x/a")
    assert waits == [Http.MAX_WAIT]                           # never sleeps longer than 30 seconds
    http, waits = make(Reply(429, headers={"Retry-After": "soon"}), Reply(200))
    http.get_json("https://x/a")
    assert waits == [5]                                       # unreadable: 5 seconds
    http, waits = make(Reply(429), Reply(429), Reply(429))
    with pytest.raises(HttpError) as raised:
        http.get_json("https://x/a")
    assert raised.value.status == 429


def test_get_json_retries_server_errors_but_not_client_errors():
    http, waits = make(Reply(503), Reply(502), Reply(200))
    assert http.get_json("https://x/a") == {"ok": True} and waits == [2, 4]
    http, waits = make(Reply(404))
    with pytest.raises(HttpError) as raised:
        http.get_json("https://x/a")
    assert raised.value.status == 404 and waits == []
    http, waits = make(Reply(200, body=b"<html>"))
    with pytest.raises(HttpError) as raised:
        http.get_json("https://x/a")
    assert "Invalid JSON" in str(raised.value) and raised.value.status == 200


def test_send_returns_every_status():
    http, waits = make(Reply(401, body=b'{"error": "no"}', headers={"X": "1"}))
    response = http.send("POST", "https://x/b", json_body={"a": 1}, form={"f": 2})
    assert (response.status, response.data, response.headers) == (401, {"error": "no"}, {"X": "1"})
    call = http.session.calls[0]
    assert (call["method"], call["json"], call["data"]) == ("POST", {"a": 1}, {"f": 2})
    http, _ = make(Reply(200, body=b""))
    assert http.send("GET", "https://x/b").data is None       # empty body
    http, _ = make(Reply(200, body=b"not json"))
    response = http.send("GET", "https://x/b")
    assert response.data is None and response.content == b"not json"


def test_send_429_waits_only_within_max_wait():
    http, waits = make(Reply(429, headers={"Retry-After": "4"}), Reply(200))
    assert http.send("GET", "https://x/b", max_wait=10).status == 200 and waits == [4]
    http, waits = make(Reply(429, headers={"Retry-After": "60"}))
    assert http.send("GET", "https://x/b", max_wait=10).status == 429 and waits == []   # too long: hand it back


def test_send_retries_server_and_network_errors():
    http, waits = make(Reply(500), requests.ConnectionError("x"), Reply(200), retries=3)
    assert http.send("GET", "https://x/b").status == 200 and waits == [2, 4]
    http, waits = make(Reply(500), Reply(500), Reply(500))
    assert http.send("GET", "https://x/b").status == 500      # out of retries: the caller decides
    http, _ = make(*[requests.ConnectionError("x")] * 3)
    with pytest.raises(HttpError):
        http.send("GET", "https://x/b")


def test_the_session_is_made_once_with_the_user_agent():
    http = Http("SpongeTV/9.9")
    first = http.session
    assert first is http.session and first.headers["User-Agent"] == "SpongeTV/9.9"
