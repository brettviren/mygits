# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""A small JSON-over-HTTP client for forge REST APIs (standard library only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


class HttpError(RuntimeError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def request(method: str, url: str, headers: dict | None = None, data=None,
            params: dict | None = None, timeout: float = 30):
    """(status, decoded JSON or None).  Raises HttpError for 4xx/5xx and for
    failures to connect (status 0)."""
    if params:
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url += ("&" if "?" in url else "?") + q
    body = None
    hdrs = {"Accept": "application/json", "User-Agent": "mygits"}
    hdrs.update(headers or {})
    if data is not None:
        body = json.dumps(data).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e:
        raw = e.read() or b""
        try:
            detail = json.loads(raw).get("message") or raw.decode(errors="replace")
        except (ValueError, AttributeError):
            detail = raw.decode(errors="replace")
        raise HttpError(e.code, f"{method} {url.split('?')[0]}: HTTP {e.code} "
                                f"{str(detail).strip()[:200]}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise HttpError(0, f"{method} {url.split('?')[0]}: {e}") from None


def quote(path: str) -> str:
    """A project path as one URL segment (GitLab's 'group%2Fname')."""
    return urllib.parse.quote(path, safe="")
