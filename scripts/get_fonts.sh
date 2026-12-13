#!/usr/bin/env bash
# Downloads Andika (SIL Open Font License) into assets/fonts so it is embedded in every EPUB.
# Andika keeps a, o, l, I and 1 easy to tell apart, which helps early readers.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p assets/fonts
base="https://github.com/google/fonts/raw/main/ofl/andika"
for f in Andika-Regular.ttf Andika-Bold.ttf OFL.txt; do
  curl -fsSL -o "assets/fonts/$f" "$base/$f"
  echo "downloaded assets/fonts/$f"
done
