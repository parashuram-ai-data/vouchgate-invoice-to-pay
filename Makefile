# VouchGate — one-command setup, proof, and demo.
#   make setup   create .venv and install pinned dependencies (+ dev)
#   make demo    full-story demo (green, amber+approve+post, red, malicious, scale)
#   make verify  tests + ruff + eval gate + safety gate (what CI runs)
PY := .venv/bin/python

.PHONY: setup test lint eval safety verify demo demo-phase2 demo-phase3 \
        load-test load-test-1m roi api ui docker-build docker-up clean

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -e ".[dev]"

test:
	$(PY) -m pytest -q

lint:
	.venv/bin/ruff check app tests ui

eval:
	$(PY) -m app.cli eval --phase2

safety:
	$(PY) -m app.cli safety-eval

verify: test lint eval safety

demo:
	$(PY) -m app.cli demo

demo-phase2:
	$(PY) -m app.cli demo-phase2

demo-phase3:
	$(PY) -m app.cli demo-phase3

load-test:
	$(PY) -m app.cli load-test --invoices 100000 --ocr-probe

load-test-1m:
	$(PY) -m app.cli load-test --invoices 1000000

roi:
	$(PY) -m app.cli roi-report

api:
	.venv/bin/uvicorn app.api:app --port 8000

ui:
	.venv/bin/streamlit run ui/streamlit_app.py

docker-build:
	docker build -t vouchgate:1.0.0 .

docker-up:
	docker compose up --build

clean:
	rm -rf data .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -not -path "./.venv/*" -exec rm -rf {} +
