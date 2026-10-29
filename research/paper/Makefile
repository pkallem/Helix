# Needs a LaTeX installation (latexmk with pdflatex and bibtex). `make check` needs only Python 3.
PYTHON ?= python3

main.pdf: main.tex references.bib $(wildcard tables/*.tex) $(wildcard ../results/*.tex)
	latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex

check:
	$(PYTHON) check.py

clean:
	latexmk -C main.tex

.PHONY: check clean
