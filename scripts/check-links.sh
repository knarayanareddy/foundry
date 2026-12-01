#!/usr/bin/env bash
# Verify relative file links in markdown docs resolve (community pattern: link-checked docs).
set -u
fail=0
while IFS= read -r f; do
  dir=$(dirname "$f")
  # extract markdown links and bare backticked repo paths
  grep -oE '\]\(([^)#http][^)]*)\)|`([a-zA-Z0-9_./-]+\.(md|py|yml|toml|sh))`' "$f" 2>/dev/null \
    | sed -E 's/^\]\(//; s/\)$//; s/^`//; s/`$//' \
    | while IFS= read -r link; do
        case "$link" in
          ""|http*|\#*) continue ;;
          # bare filenames (no slash) are prose references to generated/template
          # artifacts (plan.md, run-log.md), not repo links — only check real paths
          */*) ;;
          *) continue ;;
        esac
        if [ ! -e "$dir/$link" ] && [ ! -e "$link" ]; then
          echo "BROKEN LINK in $f -> $link"; exit 1
        fi
      done || fail=1
done < <(find . -name '*.md' -not -path './.git/*' -not -path './node_modules/*' -not -path './evidence/runs/*')
if [ "$fail" -ne 0 ]; then echo "check-links: failures above"; exit 1; fi
echo "check-links: ok"
