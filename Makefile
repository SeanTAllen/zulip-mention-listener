.PHONY: test contract acceptance

test:
	python3 -m unittest discover -s tests -v

contract:
	python3 -m unittest discover -s tests -p test_contract.py -v

acceptance:
	tests/acceptance.sh
