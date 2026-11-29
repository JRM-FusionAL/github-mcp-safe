"""
Safe GitHub API client with built-in rate limiting and an access policy.

Every credentialed request passes through ``SafeGitHubClient._send``:
the destination is validated against the configured GitHub API origin,
the operation is classified as read or write, the repository is checked
against the policy, and only then is a bearer token chosen and attached.
Redirects are never followed.

Author: Jonathan Melton (@JonathanMelton-FusionAL)
License: MIT
"""

import dataclasses
import logging
import os
import re
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx

from .policy import (
    ENV_READ_TOKEN,
    Policy,
    PolicyError,
    normalize_origin,
)
from .rate_limiter import GitHubRateLimiter, get_limiter

logger = logging.getLogger(__name__)

_FORBIDDEN_KWARGS = {"headers", "follow_redirects", "auth", "cookies", "extensions"}
_MUTATION_RE = re.compile(r"\b(mutation|subscription)\b", re.IGNORECASE)
_GQL_BLOCK_STRING = re.compile(r'"""[\s\S]*?"""')
_GQL_STRING = re.compile(r'"(?:\\.|[^"\\\n])*"')
_GQL_COMMENT = re.compile(r"#[^\n]*")


def is_graphql_mutation(query: str) -> bool:
    """True if the document contains anything other than read-only queries (fail closed)."""
    stripped = _GQL_BLOCK_STRING.sub("", query)
    stripped = _GQL_STRING.sub("", stripped)
    stripped = _GQL_COMMENT.sub("", stripped)
    return bool(_MUTATION_RE.search(stripped))


class SafeGitHubClient:
    """GitHub API client: read-only by default, writes only with an explicit grant."""

    def __init__(
        self,
        token: Optional[str] = None,
        limiter: Optional[GitHubRateLimiter] = None,
        user_agent: str = "github-mcp-safe/1.0",
        base_url: Optional[str] = None,
        policy: Optional[Policy] = None,
    ):
        self.token = token or os.getenv(ENV_READ_TOKEN)
        if not self.token:
            raise ValueError(f"GitHub read token required (set {ENV_READ_TOKEN} env var)")

        self.policy = policy or Policy.from_env()
        if base_url is not None:
            self.policy = dataclasses.replace(self.policy, api_origin=base_url.rstrip("/"))
        self._scheme, self._host, self._port, self._prefix = normalize_origin(
            self.policy.api_origin
        )
        self.base_url = self.policy.api_origin

        self.limiter = limiter or get_limiter()
        self.user_agent = user_agent
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            timeout=30.0,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            follow_redirects=False,
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._client:
            await self._client.aclose()

    # ------------------------------------------------------------------ policy

    def _headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "User-Agent": self.user_agent,
            "X-GitHub-Api-Version": "2022-11-28",
            "Accept": "application/vnd.github+json",
        }

    def _resolve(self, target: str) -> tuple[str, str]:
        """Return (absolute URL, API-relative path). Raises PolicyError for foreign origins."""
        if target.startswith("/") and not target.startswith("//"):
            if "?" in target or "#" in target:
                raise PolicyError("pass query parameters via params, not in the path")
            return f"{self.base_url}{target}", target
        parts = urlsplit(target)
        try:
            port = parts.port or (443 if parts.scheme == "https" else None)
        except ValueError:
            raise PolicyError("invalid URL port") from None
        if (
            parts.scheme != self._scheme
            or (parts.hostname or "").lower() != self._host
            or port != self._port
            or parts.username
            or parts.password
        ):
            raise PolicyError("destination is not the configured GitHub API origin")
        if self._prefix and not (parts.path == self._prefix or parts.path.startswith(self._prefix + "/")):
            raise PolicyError("destination is outside the configured GitHub API path")
        rel = parts.path[len(self._prefix):] or "/"
        return target, rel

    def _check_path(self, rel: str, write: bool, token: str) -> None:
        """Scope check on an API-relative path (query string already excluded)."""
        if "%" in rel or "\\" in rel:
            raise PolicyError("encoded or backslash path segments are not allowed")
        segs = rel.split("/")[1:]
        if any(s in ("", ".", "..") for s in segs):
            raise PolicyError("path contains empty or dot segments")
        if segs[0] == "repos":
            if len(segs) < 3:
                raise PolicyError("repository path is incomplete")
            repo = f"{segs[1]}/{segs[2]}"
            if write:
                self.policy.check_write(repo, token)
            else:
                self.policy.check_read(repo)
            return
        if write:
            raise PolicyError("writes are only allowed under /repos/{owner}/{repo}")
        if rel == "/rate_limit" or self.policy.allowed_repos is None:
            return
        raise PolicyError("only /repos/... and /rate_limit are allowed when a repository allowlist is set")

    async def _send(
        self, method: str, target: str, *, write: bool, params=None, json=None, **kwargs
    ) -> Any:
        bad = _FORBIDDEN_KWARGS & set(kwargs)
        if bad:
            raise PolicyError(f"request option(s) not allowed: {', '.join(sorted(bad))}")
        url, rel = self._resolve(target)
        self._check_path(rel, write, self.token)
        return await self._dispatch(method, url, write, params, json, kwargs)

    async def _dispatch(self, method, url, write, params, json, kwargs) -> Any:
        token = self.policy.write_token if write else self.token

        async def _request():
            if not self._client:
                raise RuntimeError("Client not initialized. Use 'async with SafeGitHubClient()'")
            resp = await self._client.request(
                method, url, params=params, json=json, headers=self._headers(token), **kwargs
            )
            resp.raise_for_status()
            self.limiter.update_from_headers(dict(resp.headers))
            return resp.json()

        return await self.limiter.execute(_request)

    # --------------------------------------------------------------------- API

    async def get(self, path: str, params: Optional[Dict[str, Any]] = None, **kwargs) -> Any:
        """Read-only GET with the read token."""
        return await self._send("GET", path, write=False, params=params, **kwargs)

    async def post(self, path: str, json: Optional[Dict[str, Any]] = None, **kwargs) -> Any:
        """REST mutation. Needs the write grant, the write token and an approved repository."""
        return await self._send("POST", path, write=True, json=json, **kwargs)

    async def graphql(
        self,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
        repo: Optional[str] = None,
    ) -> Any:
        """
        Execute a GraphQL document.

        Mutations (and subscriptions) are treated as writes. When an allowlist is
        configured, or for any write, ``repo`` ('owner/name') is required and the
        ``owner``/``repo`` variables must match it. GraphQL cannot be scoped to a
        repository by inspection alone, so repository-scoped GitHub credentials
        remain the authoritative boundary.
        """
        write = is_graphql_mutation(query)
        variables = variables or {}
        if write or self.policy.allowed_repos is not None:
            if repo is None:
                raise PolicyError("GraphQL calls must name the target repository")
            if f"{variables.get('owner')}/{variables.get('repo')}".lower() != repo.strip().lower():
                raise PolicyError("GraphQL owner/repo variables must match the target repository")
        if repo is not None:
            if write:
                self.policy.check_write(repo, self.token)
            else:
                self.policy.check_read(repo)

        url = self._graphql_url()
        token = self.policy.write_token if write else self.token

        async def _request():
            if not self._client:
                raise RuntimeError("Client not initialized")
            resp = await self._client.post(
                url,
                json={"query": query, "variables": variables},
                headers=self._headers(token),
            )
            resp.raise_for_status()
            self.limiter.update_from_headers(dict(resp.headers))

            data = resp.json()
            if "errors" in data:
                error_count = len(data["errors"])
                raise Exception(f"GraphQL returned {error_count} error(s) — check auth and rate limits")

            return data.get("data", {})

        return await self.limiter.execute(_request)

    def _graphql_url(self) -> str:
        # GitHub Enterprise Server serves REST at /api/v3 and GraphQL at /api/graphql.
        if self._prefix.endswith("/v3"):
            return f"{self._scheme}://{urlsplit(self.base_url).netloc}{self._prefix[:-2]}graphql"
        return f"{self.base_url}/graphql"
