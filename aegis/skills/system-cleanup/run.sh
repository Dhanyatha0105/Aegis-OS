#!/bin/bash
# System cleanup skill

MODE="${1:-dry-run}"

echo "=== System Cleanup ==="
echo ""

# Check brew cache
if command -v brew &>/dev/null; then
    BREW_CACHE=$(du -sh "$(brew --cache)" 2>/dev/null | cut -f1)
    echo "Homebrew cache: ${BREW_CACHE:-unknown}"
fi

# Check pip cache
PIP_CACHE=$(pip3 cache info 2>/dev/null | grep "Package" || echo "unknown")
echo "Pip cache: $PIP_CACHE"

# Check Downloads folder size
if [ -d ~/Downloads ]; then
    DL_SIZE=$(du -sh ~/Downloads 2>/dev/null | cut -f1)
    DL_COUNT=$(find ~/Downloads -maxdepth 1 -type f | wc -l | tr -d ' ')
    echo "Downloads: ${DL_SIZE} (${DL_COUNT} files)"
fi

# Check trash
if [ -d ~/.Trash ]; then
    TRASH_SIZE=$(du -sh ~/.Trash 2>/dev/null | cut -f1)
    echo "Trash: ${TRASH_SIZE}"
fi

# /tmp size
TMP_SIZE=$(du -sh /tmp 2>/dev/null | cut -f1)
echo "/tmp: ${TMP_SIZE}"

echo ""

if [ "$MODE" = "clean" ]; then
    echo "Cleaning..."
    # Only safe operations
    [ -d ~/.Trash ] && rm -rf ~/.Trash/* 2>/dev/null && echo "✅ Emptied Trash"
    command -v brew &>/dev/null && brew cleanup -s 2>/dev/null && echo "✅ Cleaned Homebrew cache"
    pip3 cache purge 2>/dev/null && echo "✅ Cleaned pip cache"
    echo "Done!"
else
    echo "Run with 'clean' argument to perform cleanup."
fi
