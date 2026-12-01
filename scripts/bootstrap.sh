#!/usr/bin/env bash
# Fresh-setup bootstrap: clone -> green tests, one command.
set -euo pipefail
command -v python3 >/dev/null || { echo "python3 required"; exit 1; }
python3 -m unittest discover -s tests -q
python3 -m unittest discover -s factory/runner/test -t . -q
python3 -m factory.runner.runner simulate >/dev/null
echo "bootstrap OK — factory harness verified on this machine"
