PYTHON := python3
SRC_DIRS := campus_trade tests main.py web_app.py

.PHONY: help run web test lint loc clean

help:
	@echo "Available targets:"
	@echo "  make run    - Launch the interactive CLI application"
	@echo "  make web    - Launch the local browser Web GUI (http://127.0.0.1:8000)"
	@echo "  make test   - Run all unit tests and simulated user workflow tests"
	@echo "  make lint   - Run pylint static code style analysis"
	@echo "  make loc    - Count non-empty Python source lines of code"
	@echo "  make clean  - Remove temporary cache and test databases"

run:
	$(PYTHON) main.py

web:
	$(PYTHON) web_app.py

test:
	$(PYTHON) -m unittest discover -s tests -p "test_*.py" -v

lint:
	pylint --rcfile=.pylintrc $(SRC_DIRS)

loc:
	@find campus_trade tests main.py web_app.py -name "*.py" | xargs grep -v '^\s*$$' | wc -l

clean:
	rm -rf __pycache__ .pytest_cache *.db
	find . -type d -name "__pycache__" -exec rm -rf {} +
