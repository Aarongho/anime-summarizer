#!/usr/bin/env bash
# Menjalankan aplikasi secara lokal. Backend FastAPI ikut dinyalakan otomatis oleh frontend/app.py.
set -e
cd "$(dirname "$0")"
exec streamlit run frontend/app.py --server.port "${PORT:-7860}" --server.headless true
