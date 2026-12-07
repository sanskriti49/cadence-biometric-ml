#!/bin/sh
set -eu

# Validate the configured value before Nginx substitutes it into a directive.
if ! printf '%s\n' "${BBA_ORIGIN:-}" | LC_ALL=C awk '
    NR != 1 || $0 !~ /^https:\/\/([A-Za-z0-9.-]+|\[[A-Fa-f0-9:.]+\])(:[0-9]+)?$/ { exit 1 }
    /\]:[0-9]+$/ || /^https:\/\/[A-Za-z0-9.-]+:/ {
        sub(/^.*:/, "")
        if ($0 + 0 < 1 || $0 + 0 > 65535) exit 1
    }
'; then
    echo "BBA_ORIGIN must be an exact HTTPS origin with an optional valid port." >&2
    exit 1
fi
