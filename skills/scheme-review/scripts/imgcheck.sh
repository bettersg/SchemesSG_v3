#!/bin/sh
# usage: imgcheck.sh URL... -> HTTP status, content type, bytes and pixel size of each image (macOS sips).
for u in "$@"; do
  f=$(mktemp)
  code=$(curl -sL -A 'Mozilla/5.0' -o "$f" -w '%{http_code} %{content_type}' "$u")
  dims=$(sips -g pixelWidth -g pixelHeight "$f" 2>/dev/null | awk '/pixel/{printf "%s ", $2}')
  echo "$code bytes=$(wc -c <"$f" | tr -d ' ') dims=[$dims] $u"
  rm -f "$f"
done
