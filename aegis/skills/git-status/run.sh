#!/bin/bash
# Git status skill
DIR="${1:-.}"
cd "$DIR" 2>/dev/null || { echo "Directory not found: $DIR"; exit 1; }

if ! git rev-parse --is-inside-work-tree &>/dev/null; then
    echo "Not a git repository: $DIR"
    exit 1
fi

echo "Repository: $(basename $(git rev-parse --show-toplevel))"
echo "Branch: $(git branch --show-current)"
echo ""
echo "Status:"
git status --short
echo ""
echo "Recent commits:"
git log --oneline -5
