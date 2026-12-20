#!/bin/bash
source .venv/bin/activate
PYTHONPATH=. streamlit run src/autmod/ui/app.py "$@"
