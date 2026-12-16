from focuslock import sites


def test_normaliza_variacoes():
    assert sites.normalize_pattern("github.com") == "github.com"
    assert sites.normalize_pattern("https://docs.github.com/pt/") == "docs.github.com"
    assert sites.normalize_pattern("www.instagram.com") == "instagram.com"
    assert sites.normalize_pattern("instagram.com.") == "instagram.com"
    assert sites.normalize_pattern("não é domínio") is None
    assert sites.normalize_pattern("") is None


def test_allowlist_com_e_sem_subdominio():
    rules = [{"pattern": "github.com", "include_subdomains": True},
             {"pattern": "chatgpt.com", "include_subdomains": False}]
    assert sites.is_allowed("https://github.com/a", rules)
    assert sites.is_allowed("https://docs.github.com/a", rules)
    assert sites.is_allowed("https://chatgpt.com/", rules)
    assert not sites.is_allowed("https://chat.openai.com/", rules)
    assert not sites.is_allowed("https://facebook.com/", rules)


def test_esquemas_locais_nao_sao_bloqueados():
    assert sites.is_allowed("chrome://newtab", [])
    assert sites.is_allowed("file:///C:/x.txt", [])
    assert sites.is_allowed("http://127.0.0.1:5000/api", [])


def test_regras_dnr_primeira_prioridade_bloqueia():
    rules = sites.dnr_rules([
        {"pattern": "github.com", "include_subdomains": True},
        {"pattern": "chatgpt.com", "include_subdomains": False},
    ])
    assert rules[0]["priority"] == 1
    assert rules[0]["action"]["type"] == "redirect"
    allows = [r for r in rules if r["action"]["type"] == "allow"]
    assert len(allows) == 2
    assert all(r["priority"] > rules[0]["priority"] for r in allows)
    assert allows[0]["condition"]["requestDomains"] == ["github.com"]
    assert allows[1]["condition"]["regexFilter"].startswith("^https?://chatgpt")
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids))
