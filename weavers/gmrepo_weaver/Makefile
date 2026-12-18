.PHONY: help test test-live verify lint fmt
help:
	@echo "test    - run conformance + golden tests"
	@echo "test-live - run the targeted live API mini-builds"
	@echo "verify  - check the weaver conforms to weaver.spec.toml"
	@echo "lint    - ruff check"
	@echo "fmt     - ruff format"

test:
	uv run --extra test python -m pytest -q

test-live:
	BRAIDWORKS_DATA_DIR="$${BRAIDWORKS_DATA_DIR:-$(abspath ../../.live-data)}" BRAIDWORKS_RUN_LIVE=1 uv run --extra test python -m pytest tests/test_e2e_live.py -v

verify:
	uv run --extra test weaverkit verify --spec weaver.spec.toml --package gmrepo_weaver

lint:
	uvx ruff==0.16.10 check .

fmt:
	uvx ruff==0.16.10 format .
