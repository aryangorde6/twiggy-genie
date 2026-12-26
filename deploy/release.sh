#!/bin/bash
# Put the last commit on the server: upload it, build it there and start it.
#   SITE=genie.example.com STACK=twiggy-genie deploy/release.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SITE:?}" "${STACK:=twiggy-genie}"
[ -z "$(git status --porcelain)" ] || { echo "Commit first. Only committed files are released." >&2; exit 1; }
release=$(git rev-parse --short HEAD)
output() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
server=$(output InstanceId) bucket=$(output UploadBucket)

git archive --format=tar.gz HEAD app data deploy Dockerfile pyproject.toml uv.lock | aws s3 cp - "s3://$bucket/$release.tgz"
link=$(aws s3 presign "s3://$bucket/$release.tgz" --expires-in 600)

read -r -d '' steps <<STEPS || true
set -euo pipefail
cd /srv/genie
rm -rf next && mkdir next && curl -fsS '$link' | tar xz -C next
docker build -q -t twiggy-genie:$release next
cp next/deploy/compose.yaml next/deploy/Caddyfile next/deploy/genie.env next/deploy/clean-up.sql .
umask 077
touch .env
for name in DB_PASSWORD APP_DB_PASSWORD SECRET_KEY; do
  grep -q "^\$name=" .env || echo "\$name=\$(openssl rand -hex 24)" >> .env
done
sed -i '/^SITE=/d;/^RELEASE=/d' .env
printf 'SITE=%s\nRELEASE=%s\n' '$SITE' '$release' >> .env
docker compose up -d --wait db
bash next/deploy/app-role.sh
docker compose up -d --wait --wait-timeout 180
docker compose exec -T web caddy reload --config /etc/caddy/Caddyfile
docker image prune -af --filter until=48h > /dev/null
# Docker restarts a program that stops, not one that hangs. The first line does, within five minutes.
cat > /etc/cron.d/genie <<CRON
*/5 * * * * root docker ps -q --filter health=unhealthy | xargs -r docker restart
40 21 * * * root cd /srv/genie && docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U genie -d genie < clean-up.sql
CRON
docker compose ps --format 'table {{.Service}}\t{{.Status}}'
STEPS

parameters=$(python3 -c 'import json, sys; print(json.dumps({"commands": ["cat > /tmp/release.sh <<\"END_OF_RELEASE\"\n" + sys.stdin.read() + "\nEND_OF_RELEASE\nbash /tmp/release.sh; code=$?; rm -f /tmp/release.sh; exit $code"]}))' <<< "$steps")
id=$(aws ssm send-command --instance-ids "$server" --document-name AWS-RunShellScript --comment "release $release" \
  --timeout-seconds 600 --parameters "$parameters" --query Command.CommandId --output text)
result() { aws ssm get-command-invocation --command-id "$id" --instance-id "$server" --query "$1" --output text; }
sleep 3
while [[ $(result Status) =~ ^(Pending|InProgress|Delayed)$ ]]; do sleep 3; done
result '[StandardOutputContent, StandardErrorContent]'
[ "$(result Status)" = Success ]
