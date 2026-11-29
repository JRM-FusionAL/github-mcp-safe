"""
Access policy for github-mcp-safe.

Reads are the default. Writes need three independent things: an explicit
write grant (GITHUB_WRITES_ENABLED), a separate write credential
(GITHUB_WRITE_TOKEN, different from GITHUB_TOKEN) and a non-empty approved
repository set (GITHUB_ALLOWED_REPOS) that contains the target repository.
Credentialed requests are pinned to the configured GitHub API origin.

License: MIT
"""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field
from typing import FrozenSet, Mapping, Optional
from urllib.parse import urlsplit

DEFAULT_API_ORIGIN = "https://api.github.com"

ENV_READ_TOKEN = "GITHUB_TOKEN"
ENV_WRITE_TOKEN = "GITHUB_WRITE_TOKEN"
ENV_WRITES_ENABLED = "GITHUB_WRITES_ENABLED"
ENV_ALLOWED_REPOS = "GITHUB_ALLOWED_REPOS"
ENV_API_URL = "GITHUB_API_URL"

_SEGMENT = r"[A-Za-z0-9_.-]+"
_REPO_RE = re.compile(rf"^({_SEGMENT})/({_SEGMENT})$")
_TRUE = {"1", "true", "yes", "on"}


class PolicyError(PermissionError):
    """A request was refused by the access policy. No request was sent."""


def normalize_repo(repo: str) -> str:
    """Return 'owner/name' (lowercased) or raise PolicyError for anything else."""
    if not isinstance(repo, str):
        raise PolicyError("repository must be a string in 'owner/name' form")
    m = _REPO_RE.match(repo.strip())
    if not m or any(set(part) == {"."} for part in m.groups()):
        raise PolicyError("repository must be in 'owner/name' form")
    return repo.strip().lower()


def normalize_origin(url: str) -> tuple[str, str, int, str]:
    """Validate an API base URL; return (scheme, host, port, path-prefix)."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise PolicyError("GitHub API origin must be an https URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise PolicyError("GitHub API origin must not contain credentials, query or fragment")
    try:
        port = parts.port or 443
    except ValueError:
        raise PolicyError("GitHub API origin has an invalid port") from None
    return "https", parts.hostname.lower(), port, parts.path.rstrip("/")


@dataclass(frozen=True)
class Policy:
    api_origin: str = DEFAULT_API_ORIGIN
    # None = no allowlist configured; frozenset = approved repos ('owner/name', lowercase)
    allowed_repos: Optional[FrozenSet[str]] = None
    writes_enabled: bool = False
    write_token: Optional[str] = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Policy":
        env = os.environ if env is None else env
        raw = (env.get(ENV_ALLOWED_REPOS) or "").strip()
        allowed = None
        if raw:
            allowed = frozenset(normalize_repo(r) for r in raw.split(",") if r.strip())
        origin = (env.get(ENV_API_URL) or DEFAULT_API_ORIGIN).strip()
        normalize_origin(origin)
        return cls(
            api_origin=origin.rstrip("/"),
            allowed_repos=allowed,
            writes_enabled=(env.get(ENV_WRITES_ENABLED) or "").strip().lower() in _TRUE,
            write_token=(env.get(ENV_WRITE_TOKEN) or "").strip() or None,
        )

    def check_read(self, repo: str) -> str:
        """Reads: any repo when no allowlist is set, otherwise only approved repos."""
        repo = normalize_repo(repo)
        if self.allowed_repos is not None and repo not in self.allowed_repos:
            raise PolicyError(f"repository {repo} is not in {ENV_ALLOWED_REPOS}")
        return repo

    def check_write(self, repo: str, read_token: Optional[str] = None) -> str:
        """Writes fail closed: grant + separate credential + allowlist containing repo."""
        repo = normalize_repo(repo)
        if not self.writes_enabled:
            raise PolicyError(f"writes are disabled (set {ENV_WRITES_ENABLED}=true to grant)")
        if not self.write_token:
            raise PolicyError(f"writes need a separate credential in {ENV_WRITE_TOKEN}")
        if read_token and hmac.compare_digest(read_token, self.write_token):
            raise PolicyError(f"{ENV_WRITE_TOKEN} must differ from {ENV_READ_TOKEN}")
        if not self.allowed_repos:
            raise PolicyError(f"writes require {ENV_ALLOWED_REPOS} to be set")
        if repo not in self.allowed_repos:
            raise PolicyError(f"repository {repo} is not in {ENV_ALLOWED_REPOS}")
        return repo
