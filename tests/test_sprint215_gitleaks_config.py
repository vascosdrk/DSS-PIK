"""
Sprint 2.15 Automated Verification Suite — Lightweight Gitleaks Secret Scanning:
1. Valid TOML syntax for `.gitleaks.toml`, `[extend] useDefault = true`, and custom DSS-PIK rules.
2. Custom `dsspik-external-api-key` regex detection against dynamically constructed synthetic keys
   and non-matching on explicit placeholders.
3. Free open-source GitHub Actions workflow (`.github/workflows/gitleaks.yml`) using Gitleaks CLI
   with `--config=.gitleaks.toml` and `--redact` (no paid `GITLEAKS_LICENSE` dependency).
4. Local pre-commit hook (`.githooks/pre-commit`) and operator documentation (`SECURITY_SECRETS.md`).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_gitleaks_config() -> dict:
    cfg_path = ROOT_DIR / ".gitleaks.toml"
    assert cfg_path.is_file(), ".gitleaks.toml must exist at repository root"
    return tomllib.loads(cfg_path.read_text(encoding="utf-8"))


def test_gitleaks_toml_syntax_extend_and_custom_rules():
    cfg = _load_gitleaks_config()

    assert cfg.get("extend", {}).get("useDefault") is True

    rules = cfg.get("rules", [])
    by_id = {r.get("id"): r for r in rules}

    assert "dsspik-external-api-key" in by_id
    ext_rule = by_id["dsspik-external-api-key"]
    assert "dsspik_" in (ext_rule.get("keywords") or [])
    ext_re = re.compile(ext_rule["regex"])

    # Dynamically build a realistic synthetic key so this test contains no literal secret
    synthetic_key = "".join(["dsspik", "_", "Ab3Cd9Ef2Gh7Ij4Kl8Mn0Pq5Rs1Tu"])
    assert ext_re.search(synthetic_key) is not None
    assert ext_re.search("MASUKKAN_KUNCI_API_ANDA") is None
    assert ext_re.search("") is None
    assert ext_re.search("dsspik_short") is None

    assert "dsspik-hardcoded-jwt-or-db-password" in by_id
    pwd_rule = by_id["dsspik-hardcoded-jwt-or-db-password"]
    pwd_re = re.compile(pwd_rule["regex"])

    # Synthetic hardcoded literals MUST still match (.env unquoted & quoted literal)
    synthetic_env_assign = "CEWS_DB_PASSWORD=" + "".join(["Pr0d", "S3cr3t", "Key99"])
    synthetic_quoted_assign = 'CEWS_DB_PASSWORD = "' + "".join(["Pr0d", "S3cr3t", "Key99"]) + '"'
    assert pwd_re.search(synthetic_env_assign) is not None
    assert pwd_re.search(synthetic_quoted_assign) is not None
    assert pwd_re.search("CEWS_DB_PASSWORD=") is None

    # Runtime Python expressions and variable references MUST NOT trigger false positives
    for safe_runtime_line in (
        "DSS_PIK_SESSION_SECRET = session_secret",
        "DSS_PIK_SESSION_SECRET = secrets.token_hex(32)",
        'DSS_PIK_SESSION_SECRET = secrets.token_urlsafe(32)',
        'CEWS_DB_PASSWORD = os.getenv("CEWS_DB_PASSWORD", "")',
        'DSS_PIK_PASSWORD = os.environ.get("DSS_PIK_PASSWORD", "")',
    ):
        assert pwd_re.search(safe_runtime_line) is None, f"Runtime line should not match: {safe_runtime_line}"


def test_gitleaks_allowlist_precision_without_blanket_test_exclusion():
    cfg = _load_gitleaks_config()
    allowlist = cfg.get("allowlist", {})
    paths = allowlist.get("paths", [])
    regexes = allowlist.get("regexes", [])

    # Template files and lockfile are allowlisted
    assert any(re.search(p, "deploy/env/.env.example") for p in paths)
    assert any(re.search(p, ".env.example") for p in paths)
    assert any(re.search(p, "frontend/package-lock.json") for p in paths)

    # Do NOT blanket-allowlist tests/ so real leaked secrets in tests/ are still caught
    assert not any(re.search(p, "tests/some_random_test.py") for p in paths)

    # Explicit mock/placeholder tokens are allowlisted cleanly
    for safe_token in (
        "MASUKKAN_KUNCI_API_ANDA",
        "REPLACE_WITH_STRONG_UNIQUE_APP_PASSWORD",
        "dsspik_test_01234567890123456789",
        "dsspik_dummy_01234567890123456789",
        "dsspik_example_01234567890123456789",
    ):
        assert any(re.search(r, safe_token) for r in regexes), f"Expected placeholder '{safe_token}' to match allowlist"


def test_github_actions_gitleaks_workflow_open_source_and_redacted():
    wf_path = ROOT_DIR / ".github" / "workflows" / "gitleaks.yml"
    assert wf_path.is_file(), ".github/workflows/gitleaks.yml must exist"
    text = wf_path.read_text(encoding="utf-8")

    assert "push:" in text
    assert "pull_request:" in text
    assert "workflow_dispatch:" in text
    assert "actions/checkout@v4" in text
    assert "fetch-depth: 0" in text
    assert "--config=.gitleaks.toml" in text
    assert "--redact" in text
    # Must NOT use paid gitleaks-action@v2 or require GITLEAKS_LICENSE
    assert "gitleaks/gitleaks-action" not in text
    assert "GITLEAKS_LICENSE" not in text


def test_pre_commit_hook_and_security_docs():
    hook_path = ROOT_DIR / ".githooks" / "pre-commit"
    assert hook_path.is_file(), ".githooks/pre-commit must exist"
    hook_text = hook_path.read_text(encoding="utf-8")

    assert hook_text.startswith("#!/usr/bin/env sh")
    assert "gitleaks protect --staged --config=.gitleaks.toml --redact" in hook_text
    assert "winget install Gitleaks.Gitleaks" in hook_text

    doc_path = ROOT_DIR / "SECURITY_SECRETS.md"
    assert doc_path.is_file(), "SECURITY_SECRETS.md must exist"
    doc_text = doc_path.read_text(encoding="utf-8")

    assert "git config core.hooksPath .githooks" in doc_text
    assert "gitleaks detect --source=. --config=.gitleaks.toml --redact" in doc_text
    assert "dsspik_" in doc_text
