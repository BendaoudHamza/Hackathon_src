.DEFAULT_GOAL := build

VENV ?= $(CURDIR)/.venv

ifeq ($(OS),Windows_NT)
SHELL := cmd.exe
.SHELLFLAGS := /d /c
PYTHON ?= py
ifeq ($(PYTHON),py)
PYTHON_ARGS ?= -3.12
endif
NPM ?= npm.cmd
VENV_PYTHON := $(VENV)/Scripts/python.exe
else
PYTHON ?= python3.12
NPM ?= npm
VENV_PYTHON := $(VENV)/bin/python
endif

.PHONY: setup setup-frontend setup-worker setup-vision build dev demo worker test

setup: setup-frontend setup-worker

setup-frontend:
	$(NPM) --prefix frontend ci

setup-worker:
ifeq ($(OS),Windows_NT)
	if not exist "$(VENV_PYTHON)" "$(PYTHON)" $(PYTHON_ARGS) -m venv "$(VENV)"
else
	test -x "$(VENV_PYTHON)" || "$(PYTHON)" $(PYTHON_ARGS) -m venv "$(VENV)"
endif
	"$(VENV_PYTHON)" -m pip install -r backend/requirements.txt -r backend/requirements-ocr.txt

setup-vision: setup-worker
	"$(VENV_PYTHON)" -m pip install -r backend/requirements.txt -r backend/requirements-ocr.txt -r backend/requirements-vision.txt

build: setup
	$(NPM) --prefix frontend run build

dev demo: export VERICLAIM_OCR_PYTHON = $(VENV_PYTHON)

dev:
	$(NPM) --prefix frontend run dev

demo:
	$(NPM) --prefix frontend run dev -- --mode demo --port 5175 --strictPort

worker:
	"$(VENV_PYTHON)" -m backend.evidence_worker

test:
	"$(VENV_PYTHON)" -m unittest discover -s backend/tests
	$(NPM) --prefix frontend test
