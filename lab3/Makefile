PYTHON := python3
SRC_DIRS := campus_trade tests main.py

.PHONY: help run test lint loc clean

help:
	@echo "Available targets:"
	@echo "  make run    - Launch the interactive Campus Second-Hand Trading System"
	@echo "  make test   - Run all unit tests and simulated user workflow tests"
	@echo "  make lint   - Run pylint static code style analysis"
	@echo "  make loc    - Count non-empty Python source lines of code"
	@echo "  make clean  - Remove temporary cache and test databases"

run:
	$(PYTHON) main.py

test:
	$(PYTHON) -m unittest discover -s tests -p "test_*.py" -v

lint:
	pylint --rcfile=.pylintrc $(SRC_DIRS)

loc:
	@find campus_trade tests main.py -name "*.py" | xargs grep -v '^\s*$$' | wc -l

clean:
	rm -rf __pycache__ .pytest_cache *.db
	find . -type d -name "__pycache__" -exec rm -rf {} +
