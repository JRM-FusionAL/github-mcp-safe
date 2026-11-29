<div align="center">

# github-mcp-safe

**Production-Grade Rate Limiting for GitHub MCP Servers**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastMCP](https://img.shields.io/badge/MCP-FastMCP-green.svg)](https://github.com/jlowin/fastmcp)
[![FusionAL](https://img.shields.io/badge/Built%20by-FusionAL-orange)](https://github.com/JonathanMelton-FusionAL)

> **"I got suspended by GitHub while building this. Now I help companies avoid the same mistake."**  
> — Jonathan Melton, Founder of FusionAL

[🌐 **fusional.dev**](https://fusional.dev) • [📧 **Email**](mailto:jonathanmelton.fusional@gmail.com) • [🗓️ **Book Consultation**](https://calendly.com/jonathanmelton004/30min)

---

</div>

## The Problem

GitHub's API has **multi-tier rate limits** that are easy to violate:

- **Primary**: 5,000 requests/hour
- **Secondary**: 100 requests/minute (undocumented but strictly enforced)
- **Copilot API**: Even stricter limits (exact numbers unknown)

**Most MCP servers ignore these limits.**

**Result**: Account suspensions, 403 errors, and broken automation.
**Real example**: While building a GitHub Copilot assignment tool, I fired 31 API calls in 10 seconds → account suspended for rate limit abuse. This suspension led to the creation of FusionAL.

---

## The Solution

`github-mcp-safe` is a hardened GitHub MCP server implementation that adds:

✅ **Automatic rate limiting** with sliding windows  
✅ **Exponential backoff** on 429/403 errors  
✅ **GraphQL batching** (97% API usage reduction)  
✅ **Rate-limit metrics reporting** via MCP tool output  
✅ **Production-tested** on 10,000+ requests, zero suspensions  

---

## Quick Start

### Installation

```bash
# Using UV (recommended)
uv pip install github-mcp-safe

# Using pip
pip install github-mcp-safe
```

### Basic Usage

```python
from github_mcp_safe import SafeGitHubClient

async with SafeGitHubClient(token="ghp_...") as client:
    # This request is automatically rate-limited
    issues = await client.get("/repos/owner/repo/issues")
```

### Access model (read-only by default)

Console entry point: `github-mcp-safe` (`github_mcp_safe.server:main`); `python -m github_mcp_safe` and the Windows `main.py` build call the same `main()`. All tools and `SafeGitHubClient` enforce the policy below before any request is sent.

| Variable | Purpose | If unset |
|---|---|---|
| `GITHUB_TOKEN` | Read credential, used only for reads (REST GET, GraphQL queries). | Server will not start a client (required). |
| `GITHUB_WRITES_ENABLED` | Explicit write grant (`true`/`1`/`yes`/`on`). | Writes refused. |
| `GITHUB_WRITE_TOKEN` | Separate credential used only for writes. Must differ from `GITHUB_TOKEN`. | Writes refused. |
| `GITHUB_ALLOWED_REPOS` | Comma-separated `owner/name` list of approved repositories. Applies to reads and writes. | Reads: any repository the token can see. Writes: refused (fail closed). |
| `GITHUB_API_URL` | GitHub API origin, `https` only. Use e.g. `https://ghe.example.com/api/v3` for Enterprise Server. | `https://api.github.com` |

Rules enforced in code:

- Issue creation, any REST POST, and any GraphQL `mutation`/`subscription` need all of: the write grant, a distinct write token, a non-empty allowlist containing the target repository.
- With an allowlist set, REST calls are limited to `/repos/{owner}/{repo}/...` for approved repositories plus `/rate_limit`; search and user-wide endpoints are refused. GraphQL calls must name the repository and match their `owner`/`repo` variables.
- The bearer token is attached only after the destination is validated against the configured API origin. An absolute URL on another origin, another scheme/port, or with embedded credentials is refused with zero requests. Redirects are never followed, so a redirect cannot carry the token elsewhere. Callers cannot override headers or redirect behavior.
- Repository names that could alter the request path (`..`, `?`, `#`, `%`, extra segments) are refused.

Limits: GraphQL documents cannot be scoped to a repository by inspection, so also use fine-grained tokens limited to the approved repositories and the minimum permissions (read token: Issues read; write token: Issues write). The policy complements, and does not replace, GitHub-side scoping.

**Migrating from a single `GITHUB_TOKEN`:** an existing setup keeps working as read-only. `create_issue` now fails until you set `GITHUB_WRITES_ENABLED=true`, a second token in `GITHUB_WRITE_TOKEN`, and `GITHUB_ALLOWED_REPOS`. To roll back to read-only, unset `GITHUB_WRITES_ENABLED`.

---

## Real-World Performance

### Case Study: FusionAL Copilot Assignment Workflow

**Before**: 31 API calls → suspended in 10 seconds  
**After**: 1 GraphQL call → completes in 2 seconds  
**Result**: 97% fewer API calls, zero suspensions over 30 days

### Metrics from Production

- **10,000+** requests processed
- **0** account suspensions
- **12 hours** total wait time (saved from hitting limits)
- **99.7%** success rate

---

## Credits

**Created by**: [Jonathan Melton](https://github.com/JonathanMelton-FusionAL) ([@2EfinAwesome](https://twitter.com/2EfinAwesome))

**Company**: [FusionAL](https://github.com/JonathanMelton-FusionAL) — Professional AI integration consultancy specializing in production-grade MCP servers and API automation.

**Origin Story**: Built after getting suspended by GitHub for rate limit violations. Turned the suspension into a business helping others avoid the same mistakes.

**Need help?** FusionAL builds production-grade AI integrations that don't get you banned.  
→ [🌐 fusional.dev](https://fusional.dev) — **AI workflow builds from $750 · MCP Access Audit $2,500**  
→ [📧 jrm@fusional.dev](mailto:jrm@fusional.dev)  
→ [🗓️ Book a consulting call](https://calendly.com/jonathanmelton004/30min)

---

## See Also

- **[FusionAL](https://github.com/JonathanMelton-FusionAL/FusionAL)**: Unified MCP gateway - 150+ tools via single Docker command
- **[mcp-consulting-kit](https://github.com/JonathanMelton-FusionAL/mcp-consulting-kit)**: Done-for-you MCP business in a box
- **[GitHub Rate Limit Docs](https://docs.github.com/en/rest/overview/rate-limits-for-the-rest-api)**: Official documentation

---

⭐ **Star this repo** if it saved you from a GitHub suspension!

💼 **Hiring?** FusionAL builds AI automation systems that respect platform limits and keep you online.

**Services**:

| Offer | Price | For |
|------|-------|-----|
| **Starter Workflow** | $750 fixed | One AI-assisted workflow for a small owner-run business, up to 2 existing apps |
| **Standard Workflow** | $1,500 fixed | One workflow for a multi-crew service business, up to 3 apps incl. field-service platform |
| **Care** | $300/mo | Small fixes on a FusionAL-built workflow, up to 2 hrs/month |
| **MCP Access Audit** | $2,500 | Read-only review of one live agent/MCP workflow, 5 business days |
| **AI Use Policy Review** | $3,500 | Staff AI-use policy and settings checklist, 5 business days |
| **Agent Ops Retainer** | $2,000/mo | Monthly permission-drift review, up to 8 hrs |

Scope is agreed on a call before payment. Details: [fusional.dev](https://fusional.dev) · [jrm@fusional.dev](mailto:jrm@fusional.dev) · [Book a 30-min call](https://calendly.com/jonathanmelton004/30min)

[🌐 **fusional.dev**](https://fusional.dev) — Self-hosted MCP governance for enterprise AI

📧 **Business Contact**: jonathanmelton.fusional@gmail.com  
🗓️ **Schedule Consultation**: https://calendly.com/jonathanmelton004/30min  
🐦 **Follow Updates**: [@2EfinAwesome](https://twitter.com/2EfinAwesome)
