#!/usr/bin/env bash
# Executed on the server inside the project directory.
set -euo pipefail
umask 077
sha=$1
release=$2
image="pro-gifter-bot:$sha"
compose=(docker compose -p pro-gifter-bot -f compose.yaml)
previous=''
if [[ -f compose.yaml && -f .env ]]; then
    container=$("${compose[@]}" ps -aq bot)
    if [[ -n $container ]]; then
        previous=$(docker inspect --format '{{.Config.Image}}' "$container")
    fi
fi

# Keep the old Compose definition and token together for rollback.
for file in .env compose.yaml; do
    if [[ -f $file ]]; then cp "$file" "$release/previous-$file"; fi
done
cp "$release/bot.env" .env
cp "$release/compose.yaml" compose.yaml
if BOT_IMAGE="$image" "${compose[@]}" up -d --no-build --wait --wait-timeout 120; then
    exit 0
fi

if [[ -n $previous && -f $release/previous-.env && -f $release/previous-compose.yaml ]]; then
    echo "Health check failed. Restoring previous deployment." >&2
    cp "$release/previous-.env" .env
    cp "$release/previous-compose.yaml" compose.yaml
    BOT_IMAGE="$previous" "${compose[@]}" up -d --no-build --wait --wait-timeout 120
else
    echo "First deployment failed its health check. Stopping the service." >&2
    BOT_IMAGE="$image" "${compose[@]}" stop bot
fi
exit 1
