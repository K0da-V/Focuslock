"""Regras de domínio/site: normalização e comparação (FR-003)."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9\-\.]*[a-z0-9])?$")


def normalize_pattern(raw: str) -> str | None:
    """Aceita 'github.com', 'https://docs.github.com/x', 'www.site.com.' -> 'host'."""
    if not raw:
        return None
    value = raw.strip().lower()
    if not value:
        return None
    if "://" not in value and not value.startswith("//"):
        value = "//" + value
    try:
        host = urlsplit(value).hostname or ""
    except ValueError:
        return None
    host = host.rstrip(".").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or not _HOST_RE.match(host):
        return None
    if "." not in host and host != "localhost":
        return None
    return host


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def is_match(host: str, pattern: str, include_subdomains: bool) -> bool:
    host = host.rstrip(".").lower()
    pattern = pattern.rstrip(".").lower()
    if host == pattern:
        return True
    if include_subdomains and host.endswith("." + pattern):
        return True
    return False


def is_allowed(url: str, rules: list[dict]) -> bool:
    """rules: [{'pattern': 'github.com', 'include_subdomains': True}, ...]"""
    if "://" not in url:
        url = "http://" + url
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return True
    if scheme not in ("http", "https"):
        return True  # chrome://, file:, about:, data: não são bloqueados
    host = host_of(url)
    if not host:
        return True
    if host in ("localhost", "127.0.0.1"):
        return True  # acesso local usado pela própria interface
    for rule in rules:
        if is_match(host, rule["pattern"], bool(rule.get("include_subdomains", True))):
            return True
    return False


def rule_dict(site) -> dict:
    """Converte SiteRule (dataclass) em dict usado pela extensão."""
    return {"pattern": site.pattern, "include_subdomains": bool(site.include_subdomains)}


def dnr_rules(rules: list[dict], block_page: str = "blockpage.html") -> list[dict]:
    """Gera regras declarativeNetRequest: redirect de tudo (prioridade 1),
    allow nas entradas da allowlist (prioridade 2).

    - include_subdomains=True  -> requestDomains (cobre o domínio e subdomínios)
    - include_subdomains=False -> regexFilter ancorado (só o host exato)
    """
    out: list[dict] = [{
        "id": 1,
        "priority": 1,
        "action": {"type": "redirect", "redirect": {"extensionPath": f"/{block_page}"}},
        "condition": {"urlFilter": "*", "resourceTypes": ["main_frame"]},
    }]
    next_id = 100
    for rule in rules:
        pattern = rule["pattern"]
        if rule.get("include_subdomains"):
            condition = {"requestDomains": [pattern], "resourceTypes": ["main_frame"]}
        else:
            escaped = re.escape(pattern)
            condition = {"regexFilter": rf"^https?://{escaped}(:\d+)?([/?#]|$)",
                         "resourceTypes": ["main_frame"]}
        out.append({"id": next_id, "priority": 2, "action": {"type": "allow"}, "condition": condition})
        next_id += 1
    return out
