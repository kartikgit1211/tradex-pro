PYTHON := .venv/Scripts/python.exe
PYTEST := .venv/Scripts/pytest.exe
RUFF := .venv/Scripts/ruff.exe
MYPY := .venv/Scripts/mypy.exe

.PHONY: test lint typecheck seed bench frontend-test frontend-build docker-up docker-down clean

lint:
	$(RUFF) check engine simulation agents risk accounts storage api market_data strategies backtest surveillance ml scripts tests

typecheck:
	$(MYPY) engine simulation agents risk accounts storage api market_data strategies backtest surveillance ml scripts/generate_synthetic_bars.py

test:
	$(PYTEST) tests --cov --cov-report=term-missing -v

seed:
	$(PYTHON) -m scripts.seed_demo
	$(PYTHON) -m scripts.generate_synthetic_bars --bars 120 --seed 42

bench:
	$(PYTHON) -m scripts.run_phase1_benchmarks

frontend-test:
	cd frontend && npm run typecheck && npm test

frontend-build:
	cd frontend && npm run build

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage frontend/dist
