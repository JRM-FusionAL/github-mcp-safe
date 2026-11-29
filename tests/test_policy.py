import asyncio

import httpx
import pytest

from github_mcp_safe import server
from github_mcp_safe.github_client import SafeGitHubClient, is_graphql_mutation
from github_mcp_safe.policy import Policy, PolicyError

READ = "read-token-AAAA"
WRITE = "write-token-BBBB"

ALLOWED = "acme/alpha"
OTHER = "acme/beta"


def run(coro):
    return asyncio.run(coro)


def writer_env(env, **extra):
    env(
        GITHUB_TOKEN=READ,
        GITHUB_WRITE_TOKEN=WRITE,
        GITHUB_WRITES_ENABLED="true",
        GITHUB_ALLOWED_REPOS=ALLOWED,
        **extra,
    )


# ---- reads ----------------------------------------------------------------

def test_read_token_lists_issues_only_in_permitted_repo(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_ALLOWED_REPOS=ALLOWED)
    out = run(server.list_issues(ALLOWED))
    assert out["count"] == 1
    assert [r.headers["authorization"] for r in gh.requests] == [f"Bearer {READ}"]

    n = len(gh.requests)
    with pytest.raises(PolicyError):
        run(server.list_issues(OTHER))
    assert len(gh.requests) == n  # denied before any request


def test_bulk_analyze_denied_out_of_scope_and_allowed_in_scope(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_ALLOWED_REPOS=ALLOWED)
    with pytest.raises(PolicyError):
        run(server.bulk_analyze_issues(OTHER))
    assert gh.requests == []
    run(server.bulk_analyze_issues(ALLOWED))
    assert len(gh.requests) == 1 and gh.requests[0].url.path == "/graphql"


def test_legacy_single_token_is_read_only(gh, env):
    env(GITHUB_TOKEN=READ)  # legacy setup, nothing else
    assert run(server.list_issues(ALLOWED))["count"] == 1
    with pytest.raises(PolicyError, match="writes are disabled"):
        run(server.create_issue(ALLOWED, "x"))
    assert all(r.method == "GET" for r in gh.requests)


# ---- writes ---------------------------------------------------------------

def test_read_only_identity_cannot_create_issue(gh, env):
    # allowlist + write token present, but no explicit grant
    env(GITHUB_TOKEN=READ, GITHUB_WRITE_TOKEN=WRITE, GITHUB_ALLOWED_REPOS=ALLOWED)
    with pytest.raises(PolicyError, match="disabled"):
        run(server.create_issue(ALLOWED, "x"))
    # grant but no separate credential
    env(GITHUB_WRITES_ENABLED="true")
    env(GITHUB_WRITE_TOKEN="")
    with pytest.raises(PolicyError, match="separate credential"):
        run(server.create_issue(ALLOWED, "x"))
    assert gh.requests == []


def test_write_token_must_differ_from_read_token(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_WRITE_TOKEN=READ, GITHUB_WRITES_ENABLED="1", GITHUB_ALLOWED_REPOS=ALLOWED)
    with pytest.raises(PolicyError, match="must differ"):
        run(server.create_issue(ALLOWED, "x"))
    assert gh.requests == []


def test_writes_fail_closed_without_allowlist(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_WRITE_TOKEN=WRITE, GITHUB_WRITES_ENABLED="true")
    with pytest.raises(PolicyError, match="GITHUB_ALLOWED_REPOS"):
        run(server.create_issue(ALLOWED, "x"))
    assert gh.requests == []


def test_approved_writer_creates_exactly_one_issue_in_scope(gh, env):
    writer_env(env)
    out = run(server.create_issue(ALLOWED, "hello", body="b"))
    assert out["title"] == "hello"
    assert len(gh.created) == 1 and len(gh.requests) == 1
    assert gh.created[0]["path"] == f"/repos/{ALLOWED}/issues"
    assert gh.created[0]["auth"] == f"Bearer {WRITE}"  # write token, not read token


def test_out_of_scope_repo_denied_for_writes(gh, env):
    writer_env(env)
    with pytest.raises(PolicyError, match="not in GITHUB_ALLOWED_REPOS"):
        run(server.create_issue(OTHER, "x"))
    assert gh.requests == []


def test_reads_never_use_write_token(gh, env):
    writer_env(env)
    run(server.list_issues(ALLOWED))
    assert all(r.headers["authorization"] == f"Bearer {READ}" for r in gh.requests)


def test_graphql_mutation_is_a_write(gh, env):
    env(GITHUB_TOKEN=READ)
    mutation = 'mutation { addStar(input: {starrableId: "x"}) { clientMutationId } }'
    assert is_graphql_mutation(mutation)
    assert not is_graphql_mutation('query { repository(owner: "a", name: "mutation") { id } } # mutation')

    async def go(**kw):
        async with SafeGitHubClient() as c:
            return await c.graphql(mutation, {"owner": "acme", "repo": "alpha"}, **kw)

    with pytest.raises(PolicyError):  # no repo named
        run(go())
    with pytest.raises(PolicyError, match="disabled"):  # read-only identity
        run(go(repo=ALLOWED))
    assert gh.requests == []


def test_graphql_mutation_allowed_for_approved_writer_with_write_token(gh, env):
    writer_env(env)
    mutation = "mutation($owner:String!,$repo:String!){ noop }"

    async def go():
        async with SafeGitHubClient() as c:
            return await c.graphql(mutation, {"owner": "acme", "repo": "alpha"}, repo=ALLOWED)

    run(go())
    assert gh.requests[0].headers["authorization"] == f"Bearer {WRITE}"


def test_rest_non_repo_paths_blocked_when_allowlist_set(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_ALLOWED_REPOS=ALLOWED)

    async def go(path):
        async with SafeGitHubClient() as c:
            return await c.get(path)

    for bad in ["/search/issues", "/user/repos", f"/repos/{ALLOWED}/../{OTHER}/issues",
                f"/repos/{ALLOWED}/%2e%2e/{OTHER}", f"/repos/{OTHER}/issues"]:
        with pytest.raises(PolicyError):
            run(go(bad))
    assert gh.requests == []
    run(go("/rate_limit"))
    assert len(gh.requests) == 1


# ---- origin pinning -------------------------------------------------------

@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/repos/acme/alpha/issues",
        "http://api.github.com/repos/acme/alpha/issues",
        "https://api.github.com.evil.example/repos/acme/alpha/issues",
        "https://api.github.com@evil.example/repos/acme/alpha/issues",
        "https://evil.example@api.github.com/repos/acme/alpha/issues",
        "https://api.github.com:8443/repos/acme/alpha/issues",
        "//evil.example/repos/acme/alpha/issues",
        "api.github.com/repos/acme/alpha/issues",
    ],
)
def test_unapproved_origin_gets_zero_credentialed_requests(gh, env, url):
    writer_env(env)

    async def go():
        async with SafeGitHubClient() as c:
            with pytest.raises(PolicyError):
                await c.get(url)
            with pytest.raises(PolicyError):
                await c.post(url, json={"title": "x"})

    run(go())
    assert gh.requests == []


def test_absolute_url_on_configured_origin_is_allowed(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_ALLOWED_REPOS=ALLOWED)

    async def go():
        async with SafeGitHubClient() as c:
            return await c.get(f"https://api.github.com/repos/{ALLOWED}/issues?page=2")

    run(go())
    assert gh.requests[0].url.params["page"] == "2"


def test_enterprise_origin_is_pinned(gh, env):
    env(GITHUB_TOKEN=READ, GITHUB_API_URL="https://ghe.example.com/api/v3")

    async def go():
        async with SafeGitHubClient() as c:
            await c.get(f"/repos/{ALLOWED}/issues")
            with pytest.raises(PolicyError):
                await c.get(f"https://api.github.com/repos/{ALLOWED}/issues")
            with pytest.raises(PolicyError):
                await c.get(f"https://ghe.example.com/other/repos/{ALLOWED}/issues")
            await c.graphql("query { viewer { login } }")

    run(go())
    assert [(r.url.host, r.url.path) for r in gh.requests] == [
        ("ghe.example.com", f"/api/v3/repos/{ALLOWED}/issues"),
        ("ghe.example.com", "/api/graphql"),
    ]


@pytest.mark.parametrize("bad", ["http://api.github.com", "ftp://x", "https://u:p@api.github.com", "api.github.com"])
def test_insecure_or_malformed_origin_rejected(env, bad):
    env(GITHUB_TOKEN=READ, GITHUB_API_URL=bad)
    with pytest.raises(PolicyError):
        Policy.from_env()


def test_redirect_to_another_origin_does_not_carry_the_token(gh, env):
    env(GITHUB_TOKEN=READ)
    gh.redirect_to = "https://evil.example/steal"

    async def go():
        async with SafeGitHubClient() as c:
            with pytest.raises(httpx.HTTPStatusError):
                await c.get(f"/repos/{ALLOWED}/issues")

    run(go())
    assert len(gh.requests) == 1
    assert all(r.url.host == "api.github.com" for r in gh.requests)
    assert not [r for r in gh.requests if r.url.host == "evil.example"]


def test_caller_cannot_override_headers_or_redirects(gh, env):
    env(GITHUB_TOKEN=READ)

    async def go():
        async with SafeGitHubClient() as c:
            for kw in ({"follow_redirects": True}, {"headers": {"Authorization": "x"}}):
                with pytest.raises(PolicyError):
                    await c.get(f"/repos/{ALLOWED}/issues", **kw)

    run(go())
    assert gh.requests == []


def test_repo_names_that_could_alter_the_path_are_rejected(gh, env):
    env(GITHUB_TOKEN=READ)
    for bad in ["acme/..", "../alpha", "acme/alpha/issues", "acme/al?pha", "acme", "acme/alpha#x", "a/b%2f"]:
        with pytest.raises(PolicyError):
            run(server.list_issues(bad))
    assert gh.requests == []


def test_console_entry_point_goes_through_policy():
    import importlib.metadata as md

    eps = {e.name: e.value for e in md.entry_points(group="console_scripts")}
    assert eps["github-mcp-safe"] == "github_mcp_safe.server:main"
    # python -m github_mcp_safe (smithery.yaml) resolves to the same main()
    import github_mcp_safe.__main__ as m

    assert m.main is server.main
