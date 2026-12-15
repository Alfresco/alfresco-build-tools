#!/bin/bash
set -e

skills_dir=".github/skills"
readme_file="docs/README.md"

usage() {
  echo "Usage: $0 [--skills-dir DIR] [--readme-file FILE]"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --skills-dir)
      skills_dir="$2"
      shift 2
      ;;
    --readme-file)
      readme_file="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1"
      usage
      exit 2
      ;;
  esac
done

# GitHub heading anchors: lowercase, punctuation dropped, spaces turned into hyphens
anchors=$(sed -nE 's/^#+ //p' "$readme_file" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9 _-]//g; s/ /-/g')

broken=0
while IFS=: read -r file anchor; do
  [ -n "$anchor" ] || continue
  if ! grep -qxF "$anchor" <<< "$anchors"; then
    echo "$file links to docs/README.md#$anchor, which matches no heading in $readme_file"
    broken=$((broken + 1))
  fi
done < <(grep -rHoE --include=SKILL.md 'docs/README\.md#[A-Za-z0-9_-]+' "$skills_dir" | sed 's|docs/README\.md#||')

if [ "$broken" -gt 0 ]; then
  exit 1
fi
