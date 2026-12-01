"""Small JSON client used by the local scripts. Stdlib only."""

from __future__ import annotations

import json
import urllib.error
import urllib.request


def request_json(method: str, url: str, payload: dict | None = None, headers: dict | None = None, timeout: float = 15):
    data = None if payload is None else json.dumps(payload).encode()
    head = {"content-type": "application/json"}
    if headers:
        head.update(headers)
    req = urllib.request.Request(url, data=data, headers=head, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = {"raw": raw}
        return exc.code, body
