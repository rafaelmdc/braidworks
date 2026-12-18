.PHONY: help test test-live verify lint fmt
help:
	@echo "test      - run conformance + golden + unit tests (offline)"
	@echo "test-live - run the live BacDive E2E (BRAIDWORKS_RUN_LIVE=1; real network)"
	@echo "verify    - check the weaver conforms to weaver.spec.toml"
	@echo "lint      - ruff check"
	@echo "fmt       - ruff format"

test:
	uv run --extra test python -m pytest -q

test-live:
	BRAIDWORKS_DATA_DIR="$${BRAIDWORKS_DATA_DIR:-$(abspath ../../.live-data)}" BRAIDWORKS_RUN_LIVE=1 uv run --extra test python -m pytest tests/test_e2e_live.py -v

verify:
	uv run --extra test weaverkit verify --spec weaver.spec.toml --package bacdive_weaver

lint:
	uvx ruff==0.16.10 check .

fmt:
	uvx ruff==0.16.10 format .
