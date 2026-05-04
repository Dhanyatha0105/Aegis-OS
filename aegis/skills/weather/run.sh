#!/bin/bash
# Weather skill — uses wttr.in (free, no API key)
LOCATION="${1:-}"
curl -s "wttr.in/${LOCATION}?format=3" 2>/dev/null || echo "Weather service unavailable"
