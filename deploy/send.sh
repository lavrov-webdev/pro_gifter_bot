#!/usr/bin/env bash
# Runs on the GitHub runner. Secrets are provided through the process environment.
set -euo pipefail
umask 077
: "${SERVER_PORT:=22}"
[[ $GITHUB_SHA =~ ^[a-f0-9]{40}$ && $SERVER_PORT =~ ^[0-9]{1,5}$ ]]
[[ $SERVER_USER =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ && $SERVER_HOST =~ ^[a-zA-Z0-9:][a-zA-Z0-9.:-]*$ ]]
[[ $BOT_TOKEN =~ ^[0-9]+:[a-zA-Z0-9_-]+$ ]] || { echo 'Invalid BOT_TOKEN format' >&2; exit 1; }

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
printf '%s\n' "$SSH_KNOWN_HOSTS" > "$scratch/known_hosts"
printf 'BOT_TOKEN=%s\n' "$BOT_TOKEN" > "$scratch/bot.env"
export SSHPASS="$SERVER_PASSWORD"
ssh_cmd=(sshpass -e ssh -p "$SERVER_PORT" -o ConnectTimeout=20 -o StrictHostKeyChecking=yes
         -o "UserKnownHostsFile=$scratch/known_hosts" -o PreferredAuthentications=password,keyboard-interactive
         -o PubkeyAuthentication=no -l "$SERVER_USER" "$SERVER_HOST")
release="incoming-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
[[ $release =~ ^incoming-[0-9]+-[0-9]+$ ]]
base='.local/share/pro-gifter-bot'
# Separate staging directories make retries safe; the uploaded token stays mode 600.
"${ssh_cmd[@]}" "umask 077 && mkdir -p $base/$release"
cleanup() {
    "${ssh_cmd[@]}" "rm -rf -- $base/$release" || true
    rm -rf -- "$scratch"
}
trap cleanup EXIT
tar -czf - compose.yaml -C deploy activate.sh -C "$scratch" bot.env |
    "${ssh_cmd[@]}" "umask 077 && tar -xzf - -C $base/$release"
"${ssh_cmd[@]}" 'docker image load' < image.tar.gz
"${ssh_cmd[@]}" "cd $base && flock deploy.lock bash $release/activate.sh $GITHUB_SHA $release"
