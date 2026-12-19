# Common jobs for the ExtruH plotter. Run `make` to see the list.
.DEFAULT_GOAL := help
.PHONY: help pi pi-dev desktop motion css css-watch fw fw-pico fw-pico2 push-config \
        lint fmt requirements check-requirements check

help: ## Show this list
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  %-18s %s\n", $$1, $$2}'

# --- Run ---------------------------------------------------------------
pi: ## Run the Pi server (waitress)
	cd pi-server && uv run app.py

pi-dev: ## Run the Pi server with the Flask test server
	cd pi-server && uv run app.py --dev

desktop: ## Run the desktop app
	cd desktop-app && uv run main.py

motion: ## Run the motion tester (motors over USB, no Pi needed)
	cd tools/motion-tester && uv run main.py

# --- Pi server page (Tailwind) -----------------------------------------
pi-server/node_modules:
	cd pi-server && npm ci

css: pi-server/node_modules ## Build pi-server/extruh_pi/static/css/app.css
	cd pi-server && npm run build:css

css-watch: pi-server/node_modules ## Build the CSS again after each change
	cd pi-server && npm run watch:css

# --- Pico firmware -----------------------------------------------------
fw: ## Build grblHAL for pico and pico2_w (files in firmware/dist)
	./firmware/build_grblhal.sh

fw-pico: ## Build grblHAL for the Pico only
	./firmware/build_grblhal.sh -b pico

fw-pico2: ## Build grblHAL for the Pico 2 W only
	./firmware/build_grblhal.sh -b pico2_w

push-config: ## Send firmware/extruh_a3_grblhal.gcode to the Pico (PORT=/dev/ttyACM0)
	./scripts/push_grbl_config.sh $(PORT)

# --- Checks ------------------------------------------------------------
lint: ## Check the Python code and the shell scripts
	uvx ruff check .
	uvx ruff format --check .
	@if command -v shellcheck >/dev/null 2>&1; then \
		shellcheck -S warning scripts/*.sh firmware/*.sh; \
	else \
		echo "shellcheck is not installed: shell scripts not checked"; \
	fi

fmt: ## Format the Python code
	uvx ruff format .

requirements: ## Make pi-server/requirements.txt from pyproject.toml
	./scripts/sync_requirements.sh

check-requirements: ## Check that requirements.txt is up to date
	./scripts/sync_requirements.sh --check

check: lint check-requirements ## Run all checks
