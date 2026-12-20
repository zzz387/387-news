#!/usr/bin/env bash
# Keep normal Git authorization and non-fast-forward protection.
git_retry() {
  local attempt rc output
  output=$(mktemp)
  for attempt in 0 1 2 3; do
    if "$@" 2>"$output"; then
      cat "$output" >&2
      rm -f "$output"
      return 0
    else
      rc=$?
    fi
    if ! grep -Eqi 'Could not resolve|Failed to connect|Connection (reset|timed out)|curl (18|28|52|56|92)|early EOF|bad pack header|HTTP (408|429|500|502|503|504)|returned error: (408|429|500|502|503|504)' "$output" || [[ "$attempt" == 3 ]]; then
      cat "$output" >&2
      rm -f "$output"
      return "$rc"
    fi
    echo "Temporary Git transport failure, retry $((attempt+1))/3" >&2
    sleep "$((2**attempt)).$((RANDOM % 9))"
  done
}

