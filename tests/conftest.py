"""Shared fixtures: a mock GitHub with two repos, wired in via httpx.MockTransport."""

import functools

import httpx
import pytest

from github_mcp_safe import rate_limiter

READ = "read-token-AAAA"
WRITE = "write-token-BBBB"

ENV_KEYS = [
    "GITHUB_TOKEN",
    "GITHUB_WRITE_TOKEN",
    "GITHUB_WRITES_ENABLED",
    "GITHUB_ALLOWED_REPOS",
    "GITHUB_API_URL",
]


class MockGitHub:
    """Records every request; returns issues for two repos."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.created: list[dict] = []
        self.redirect_to: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.redirect_to:
            return httpx.Response(302, headers={"Location": self.redirect_to})
        if request.method == "POST" and path.endswith("/issues"):
            import json

            body = json.loads(request.content)
            self.created.append({"path": path, "body": body, "auth": request.headers["authorization"]})
            return httpx.Response(
                201,
                json={"number": len(self.created), "html_url": f"https://github.com{path}/1", "title": body["title"]},
            )
        if request.method == "GET" and path.endswith("/issues"):
            return httpx.Response(200, json=[{"number": 1, "title": f"issue in {path}"}])
        if path == "/rate_limit":
            return httpx.Response(200, json={"resources": {}})
        if path.endswith("/graphql"):
            return httpx.Response(200, json={"data": {"repository": {"issues": {"nodes": []}}}})
        return httpx.Response(404, json={"message": "not found"})

    def credentialed(self) -> list[httpx.Request]:
        return [r for r in self.requests if "authorization" in r.headers]


@pytest.fixture
def gh(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    # fresh limiter per test so no state leaks
    monkeypatch.setattr(rate_limiter, "_default_limiter", None)
    mock = MockGitHub()
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", functools.partial(real, transport=httpx.MockTransport(mock)))
    return mock


@pytest.fixture
def env(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)

    return _set
