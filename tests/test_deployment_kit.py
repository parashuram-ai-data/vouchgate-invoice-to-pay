"""Phase 4 deployment-kit gates: packaging files are sane, the customer
config template loads, versions agree, and every internal doc link
resolves — so the publish-ready zip cannot ship broken packaging."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from app import __version__
from app.config import CustomerConfig, load_config

ROOT = Path(__file__).resolve().parent.parent


def test_customer_template_loads_as_valid_config():
    template = ROOT / "config" / "customer-template.json"
    config = CustomerConfig.model_validate(json.loads(template.read_text()))
    assert "REPLACE_ME" in config.customer_name
    # Safe defaults must survive templating: thresholds, roles, tolerances.
    assert config.threshold_for("USD") == 50000.0
    assert set(config.roles) == {"viewer", "approver", "admin"}
    assert load_config().customer_name.startswith("Northgate")


def test_version_is_1_0_0_everywhere():
    assert __version__ == "1.0.0"
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert 'version = "1.0.0"' in pyproject
    assert 'version="1.0.0"' in (ROOT / "app" / "api.py").read_text()
    assert "vouchgate:1.0.0" in (ROOT / "Dockerfile").read_text() or \
        "vouchgate:1.0.0" in (ROOT / "docker-compose.yml").read_text()


def test_dockerfile_and_compose_are_sane():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert dockerfile.startswith("#")
    assert "FROM python:3.12-slim" in dockerfile
    assert "USER vouchgate" in dockerfile  # non-root
    assert "HEALTHCHECK" in dockerfile and "/health" in dockerfile
    for pinned in ("pydantic==2.14.4", "langgraph==1.3.5", "uvicorn==0.58.0"):
        assert pinned in dockerfile
        assert pinned in (ROOT / "pyproject.toml").read_text()
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "api:" in compose and "ui:" in compose
    assert "8000:8000" in compose and "8501:8501" in compose
    assert "app.api:app" in compose and "ui/streamlit_app.py" in compose
    # No real-looking secrets may be baked into packaging files.
    assert not re.search(r"(sk-|AKIA|-----BEGIN)", dockerfile + compose)


def test_makefile_targets_exist():
    makefile = (ROOT / "Makefile").read_text()
    for target in ("setup:", "test:", "lint:", "eval:", "safety:", "verify:",
                   "demo:", "load-test:", "roi:", "api:", "ui:"):
        assert target in makefile, target
    assert "pip install -e" in makefile


def test_ci_runs_all_gates():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    for gate in ("pytest", "ruff check", "eval --phase2", "safety-eval", "demo"):
        assert gate in ci, gate


def test_license_is_mit():
    license_text = (ROOT / "LICENSE").read_text()
    assert license_text.startswith("MIT License")
    assert "Parashuram G" in license_text


def test_final_docs_exist():
    for doc in ("docs/MANUAL.md", "docs/deployment-kit.md", "docs/runbook.md",
                "docs/pilot-playbook.md", "docs/demo-script.md",
                "docs/interview-qa.md", "docs/azure-mapping.md",
                "docs/results-100k.md", "docs/results-1000000.md"):
        assert (ROOT / doc).exists(), doc
    manual = (ROOT / "docs" / "MANUAL.md").read_text()
    # Results authenticity must close the manual, per the documentation standard.
    assert manual.rindex("## Results") > manual.index("## How the system improves")
    qa = (ROOT / "docs" / "interview-qa.md").read_text()
    assert qa.count("\n### Q") >= 25


def test_architecture_infographic_is_valid_svg():
    ET.parse(ROOT / "docs" / "assets" / "architecture.svg")


def test_internal_doc_links_resolve():
    link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
    broken = []
    for md in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        for target in link_re.findall(md.read_text()):
            target = target.strip().split("#")[0]
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (md.parent / target).resolve().exists():
                broken.append(f"{md.name} -> {target}")
    assert broken == []
