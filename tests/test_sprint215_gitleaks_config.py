"""
Sprint 2.15 Automated Verification Suite — Lightweight Gitleaks Secret Scanning:
1. Valid TOML syntax for `.gitleaks.toml`, `[extend] useDefault = true`, and custom single-capture-group rules.
2. Strict invariant: every custom rule with `secretGroup` has `groups == 1` and extracts a non-empty `group(1)`.
3. Custom rule matching & Gitleaks extraction + allowlist simulation on `README.md:87` and
   `docs/handover/OFFICE_MIGRATION_GUIDE.md:129`, plus runtime expression non-matching.
4. Free open-source GitHub Actions workflow (`.github/workflows/gitleaks.yml`), pre-commit hook, and docs.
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


def test_gitleaks_toml_syntax_single_capture_groups_and_custom_rules():
    cfg = _load_gitleaks_config()
    assert cfg.get("extend", {}).get("useDefault") is True

    rules = cfg.get("rules", [])
    by_id = {r.get("id"): r for r in rules}

    expected_rule_ids = (
        "dsspik-external-api-key",
        "dsspik-hardcoded-quoted-secret",
        "dsspik-hardcoded-env-secret",
    )
    for rid in expected_rule_ids:
        assert rid in by_id, f"Missing expected custom rule '{rid}'"
        rule = by_id[rid]
        compiled = re.compile(rule["regex"])
        # Strict single-capture-group invariant so Gitleaks never extracts an empty group(1)
        assert rule.get("secretGroup") == 1, f"Rule '{rid}' must explicitly set secretGroup = 1"
        assert compiled.groups == 1, f"Rule '{rid}' must have exactly 1 capture group, got {compiled.groups}"

    # 1. External API key rule
    ext_re = re.compile(by_id["dsspik-external-api-key"]["regex"])
    synthetic_key = "".join(["dsspik", "_", "Ab3Cd9Ef2Gh7Ij4Kl8Mn0Pq5Rs1Tu"])
    m_ext = ext_re.search(synthetic_key)
    assert m_ext is not None and m_ext.group(1) == synthetic_key
    assert ext_re.search("MASUKKAN_KUNCI_API_ANDA") is None
    assert ext_re.search("") is None
    assert ext_re.search("dsspik_short") is None

    # 2. Quoted secret rule & unquoted .env secret rule
    quoted_re = re.compile(by_id["dsspik-hardcoded-quoted-secret"]["regex"])
    env_re = re.compile(by_id["dsspik-hardcoded-env-secret"]["regex"])

    synthetic_secret = "".join(["Pr0d", "S3cr3t", "Key99"])
    m_q = quoted_re.search(f'CEWS_DB_PASSWORD = "{synthetic_secret}"')
    assert m_q is not None and m_q.group(1) == synthetic_secret

    m_e = env_re.search(f"CEWS_DB_PASSWORD={synthetic_secret}")
    assert m_e is not None and m_e.group(1) == synthetic_secret
    assert env_re.search("CEWS_DB_PASSWORD=") is None
    assert quoted_re.search('CEWS_DB_PASSWORD = ""') is None

    # Runtime Python expressions and variable references MUST NOT trigger either rule
    for safe_runtime_line in (
        "DSS_PIK_SESSION_SECRET = session_secret",
        "DSS_PIK_SESSION_SECRET = secrets.token_hex(32)",
        "DSS_PIK_SESSION_SECRET = secrets.token_urlsafe(32)",
        'CEWS_DB_PASSWORD = os.getenv("CEWS_DB_PASSWORD", "")',
        'DSS_PIK_PASSWORD = os.environ.get("DSS_PIK_PASSWORD", "")',
    ):
        assert quoted_re.search(safe_runtime_line) is None, f"Quoted rule false-positive: {safe_runtime_line}"
        assert env_re.search(safe_runtime_line) is None, f"Env rule false-positive: {safe_runtime_line}"


def test_gitleaks_extraction_and_allowlist_simulation_on_doc_examples():
    cfg = _load_gitleaks_config()
    allowlist = cfg.get("allowlist", {})
    paths = allowlist.get("paths", [])
    regexes = [re.compile(r) for r in allowlist.get("regexes", [])]
    env_re = re.compile(next(r["regex"] for r in cfg["rules"] if r["id"] == "dsspik-hardcoded-env-secret"))

    # Template files and lockfile are allowlisted; tests/ is NOT blanket-allowlisted
    assert any(re.search(p, "deploy/env/.env.example") for p in paths)
    assert any(re.search(p, ".env.example") for p in paths)
    assert any(re.search(p, "frontend/package-lock.json") for p in paths)
    assert not any(re.search(p, "tests/some_random_test.py") for p in paths)

    # Simulate Gitleaks v8 extraction (group 1) + global allowlist check on README.md:87 and OFFICE_MIGRATION_GUIDE.md:129
    doc_examples = [
        ("DSS_PIK_PASSWORD=your_own_strong_password", "your_own_strong_password"),
        ("CEWS_DB_PASSWORD=your_db_password_here", "your_db_password_here"),
    ]
    for line, expected_secret in doc_examples:
        m = env_re.search(line)
        assert m is not None, f"Expected env rule to parse placeholder line: {line}"
        extracted = m.group(1)
        assert extracted == expected_secret and len(extracted) > 0
        assert any(ar.search(extracted) for ar in regexes), (
            f"Extracted secret '{extracted}' must be matched by global [allowlist]"
        )

    # Explicit mock/placeholder tokens are allowlisted cleanly
    for safe_token in (
        "MASUKKAN_KUNCI_API_ANDA",
        "REPLACE_WITH_STRONG_UNIQUE_APP_PASSWORD",
        "your_db_password_here",
        "your_own_strong_password",
        "mock_invalid_key",
        "dsspik_test_01234567890123456789",
        "dsspik_dummy_01234567890123456789",
        "dsspik_example_01234567890123456789",
    ):
        assert any(ar.search(safe_token) for ar in regexes), f"Expected placeholder '{safe_token}' to match allowlist"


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
