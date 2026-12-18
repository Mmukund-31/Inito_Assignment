# Convenience targets. PY can be overridden, e.g. `make test PY=py` on Windows.
PY ?= python3
DATA ?= data

.PHONY: test eval synth adversarial run demo bench

test:
	$(PY) -m pytest -q

eval:
	$(PY) tools/evaluate.py $(DATA)/labelled-sample.txt

synth:
	$(PY) tools/synth_eval.py --apps 12 --first-seed 101

adversarial:
	$(PY) tools/adversarial.py

run:
	$(PY) run.py

demo:
	$(PY) run.py --fresh load $(DATA)/reports-week1.txt $(DATA)/reports-week2.txt $(DATA)/reports-week3.txt $(DATA)/reports-week4.txt

bench:
	$(PY) tools/bench.py --source $(DATA)/reports-week1.txt --scales 1 10 50 --memory
