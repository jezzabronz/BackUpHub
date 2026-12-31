#!/bin/bash
# Redraws the logo and every icon size. Run after changing make.py: branding/make.sh
cd "$(dirname "$0")/.." || exit 1
docker run --rm -v "$PWD:/w" -w /w debian:bookworm-slim sh -ec '
  apt-get update -qq && apt-get install -y -qq --no-install-recommends python3-fonttools fonts-liberation librsvg2-bin optipng icoutils >/dev/null 2>&1
  python3 branding/make.py
  chown -R '"$(id -u):$(id -g)"' app/static custom_components/backuphub/brand'
