#!/usr/bin/env bash
# Deploy Plane on the production host in its own Docker stack.
#
# Public ports match the local dev stack:
#   3010 web app
#   3011 admin (/god-mode/)
#   3012 API (/api/)
# All three ports are the same reverse proxy, so each page calls /api on its own origin.
#
# From a workstation this script SSHes to the server and runs there.
# On the server, run it again with --remote (the SSH path does that for you).
# Pass --build to rebuild images before restarting.
# New host: initialize a fresh PostgreSQL volume. No database or data
# migration from the previous server is required. Django still initializes
# the database schema before the API starts.
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:-43.160.216.252}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
DEPLOY_SSH_PORT="${DEPLOY_SSH_PORT:-22}"
DEPLOY_SSH_INTERFACE="${DEPLOY_SSH_INTERFACE:-}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/plane}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-feat-wiki}"
WEB_PORT=3010
ADMIN_PORT=3011
API_PORT=3012

if [[ "${1:-}" != "--remote" ]]; then
  ssh_args=(-o BatchMode=yes -o StrictHostKeyChecking=yes -p "$DEPLOY_SSH_PORT")
  if [[ -n "$DEPLOY_SSH_INTERFACE" ]]; then
    ssh_args+=(-B "$DEPLOY_SSH_INTERFACE")
  fi
  printf -v remote_command 'DEPLOY_HOST=%q DEPLOY_DIR=%q DEPLOY_BRANCH=%q bash -s -- --remote' \
    "$DEPLOY_HOST" "$DEPLOY_DIR" "$DEPLOY_BRANCH"
  for arg in "$@"; do
    printf -v remote_arg ' %q' "$arg"
    remote_command+="$remote_arg"
  done
  exec ssh "${ssh_args[@]}" "${DEPLOY_USER}@${DEPLOY_HOST}" "$remote_command" < "$0"
fi
shift

BUILD=0
for arg in "$@"; do
  case "$arg" in
    --build) BUILD=1 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

if [[ ! -f "$DEPLOY_DIR/docker-compose.yml" ]]; then
  sudo mkdir -p "$DEPLOY_DIR"
  sudo chown "$USER:$USER" "$DEPLOY_DIR"
  git clone --depth 1 --branch "$DEPLOY_BRANCH" https://github.com/360625368/MyPlane.git "$DEPLOY_DIR"
  BUILD=1
fi

cd "$DEPLOY_DIR"

if [[ -d .git ]]; then
  git checkout "$DEPLOY_BRANCH"
  git pull --ff-only origin "$DEPLOY_BRANCH"
fi

PUBLIC_HOST="$DEPLOY_HOST"
WEB_URL="http://${PUBLIC_HOST}:${WEB_PORT}"
ADMIN_URL="http://${PUBLIC_HOST}:${ADMIN_PORT}"
API_URL="http://${PUBLIC_HOST}:${API_PORT}"
ORIGINS="${WEB_URL},${ADMIN_URL},${API_URL}"
PUBLIC_HTTPS_URL=""
compose=(sudo docker compose)
if [[ -f .env ]]; then
  PUBLIC_HTTPS_URL=$(awk -F= '$1 == "PLANE_PUBLIC_HTTPS_URL" { print substr($0, index($0, "=") + 1) }' .env)
fi
if [[ -n "$PUBLIC_HTTPS_URL" ]]; then
  if [[ ! "$PUBLIC_HTTPS_URL" =~ ^https://[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$ || ! -f Caddyfile.https ]]; then
    echo "PLANE_PUBLIC_HTTPS_URL requires a bare HTTPS hostname and an existing Caddyfile.https." >&2
    exit 1
  fi
  compose+=(-f docker-compose.yml -f docker-compose.override.yml -f deployments/cli/community/docker-compose.https.yml)
  ORIGINS="$PUBLIC_HTTPS_URL,$ORIGINS"
fi

umask 077
if [[ ! -f .env || ! -f apps/api/.env || ! -f live.env ]]; then
  pg_pass="$(openssl rand -hex 24)"
  mq_pass="$(openssl rand -hex 24)"
  s3_key="$(openssl rand -hex 12)"
  s3_secret="$(openssl rand -hex 24)"
  secret_key="$(openssl rand -hex 32)"
  live_secret="$(openssl rand -hex 32)"
  cat > .env << EOF
POSTGRES_USER=plane
POSTGRES_PASSWORD=${pg_pass}
POSTGRES_DB=plane
PGDATA=/var/lib/postgresql/data
REDIS_HOST=plane-redis
REDIS_PORT=6379
RABBITMQ_HOST=plane-mq
RABBITMQ_PORT=5672
RABBITMQ_USER=plane
RABBITMQ_PASSWORD=${mq_pass}
RABBITMQ_VHOST=plane
LISTEN_HTTP_PORT=${WEB_PORT}
LISTEN_HTTPS_PORT=${ADMIN_PORT}
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=${s3_key}
AWS_SECRET_ACCESS_KEY=${s3_secret}
AWS_S3_ENDPOINT_URL=http://plane-minio:9000
AWS_S3_BUCKET_NAME=uploads
FILE_SIZE_LIMIT=5242880
USE_MINIO=1
EOF
  cat > apps/api/.env << EOF
DEBUG=0
CORS_ALLOWED_ORIGINS=${ORIGINS}
POSTGRES_USER=plane
POSTGRES_PASSWORD=${pg_pass}
POSTGRES_HOST=plane-db
POSTGRES_DB=plane
POSTGRES_PORT=5432
DATABASE_URL=postgresql://plane:${pg_pass}@plane-db:5432/plane
REDIS_HOST=plane-redis
REDIS_PORT=6379
REDIS_URL=redis://plane-redis:6379/
RABBITMQ_HOST=plane-mq
RABBITMQ_PORT=5672
RABBITMQ_USER=plane
RABBITMQ_PASSWORD=${mq_pass}
RABBITMQ_VHOST=plane
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=${s3_key}
AWS_SECRET_ACCESS_KEY=${s3_secret}
AWS_S3_ENDPOINT_URL=http://plane-minio:9000
AWS_S3_BUCKET_NAME=uploads
FILE_SIZE_LIMIT=5242880
SIGNED_URL_EXPIRATION=3600
USE_MINIO=1
WEB_URL=${WEB_URL}
GUNICORN_WORKERS=1
ADMIN_BASE_URL=${ADMIN_URL}
ADMIN_BASE_PATH=/god-mode
SPACE_BASE_URL=${WEB_URL}
SPACE_BASE_PATH=/spaces
APP_BASE_URL=${WEB_URL}
APP_BASE_PATH=/
LIVE_BASE_URL=${WEB_URL}
LIVE_BASE_PATH=/live
LIVE_SERVER_SECRET_KEY=${live_secret}
SECRET_KEY=${secret_key}
MINIO_ENDPOINT_SSL=0
API_KEY_RATE_LIMIT=60/minute
HARD_DELETE_AFTER_DAYS=60
EOF
  cat > live.env << EOF
API_BASE_URL=http://api:8000
CORS_ALLOWED_ORIGINS=${ORIGINS}
LIVE_BASE_PATH=/live
LIVE_SERVER_SECRET_KEY=${live_secret}
REDIS_HOST=plane-redis
REDIS_PORT=6379
REDIS_URL=redis://plane-redis:6379/
EOF
fi
chmod 600 .env apps/api/.env live.env

python3 - "${PUBLIC_HTTPS_URL:-$WEB_URL}" "${PUBLIC_HTTPS_URL:-$ADMIN_URL}" "$ORIGINS" "$WEB_PORT" << 'PY'
import pathlib, sys
web_url, admin_url, origins, web_port = sys.argv[1:]
updates = {
    pathlib.Path("apps/api/.env"): {
        "CORS_ALLOWED_ORIGINS": origins,
        "WEB_URL": web_url,
        "APP_BASE_URL": web_url,
        "ADMIN_BASE_URL": admin_url,
        "SPACE_BASE_URL": web_url,
        "LIVE_BASE_URL": web_url,
    },
    pathlib.Path("live.env"): {
        "CORS_ALLOWED_ORIGINS": origins,
    },
    pathlib.Path(".env"): {
        "LISTEN_HTTP_PORT": web_port,
    },
}

def upsert(path, mapping):
    lines = path.read_text().splitlines()
    seen = set()
    out = []
    for line in lines:
        key, sep, _value = line.partition("=")
        if sep and key in mapping:
            out.append(f"{key}={mapping[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in mapping.items():
        if key not in seen:
            out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n")

for path, mapping in updates.items():
    upsert(path, mapping)
PY

# Keep RabbitMQ's publisher threshold separate from its container memory limit.
printf '%s\n' 'vm_memory_high_watermark.absolute = 256MiB' > rabbitmq.production.conf
chmod 644 rabbitmq.production.conf

cat > docker-compose.override.yml << EOF
services:
  api:
    image: plane-backend:local
    depends_on:
      - plane-mq
      - plane-minio
    deploy:
      resources:
        limits:
          memory: 512M
  worker:
    image: plane-backend:local
    depends_on:
      - plane-mq
      - plane-minio
    deploy:
      resources:
        limits:
          memory: 384M
  beat-worker:
    image: plane-backend:local
    depends_on:
      - plane-mq
      - plane-minio
    deploy:
      resources:
        limits:
          memory: 256M
  migrator:
    image: plane-backend:local
    deploy:
      resources:
        limits:
          memory: 512M
  web:
    deploy:
      resources:
        limits:
          memory: 128M
  admin:
    deploy:
      resources:
        limits:
          memory: 128M
  space:
    deploy:
      resources:
        limits:
          memory: 128M
  live:
    env_file:
      - ./live.env
    depends_on:
      - api
      - plane-redis
    deploy:
      resources:
        limits:
          memory: 256M
  proxy:
    ports: !override
      - "${WEB_PORT}:${WEB_PORT}"
      - "${ADMIN_PORT}:${ADMIN_PORT}"
      - "${API_PORT}:${API_PORT}"
    environment:
      SITE_ADDRESS: ":${WEB_PORT}, :${ADMIN_PORT}, :${API_PORT}"
      FILE_SIZE_LIMIT: "5242880"
      BUCKET_NAME: uploads
      TRUSTED_PROXIES: 0.0.0.0/0
      CERT_EMAIL: ""
      CERT_ACME_CA: https://acme-v02.api.letsencrypt.org/directory
      CERT_ACME_DNS: ""
    deploy:
      resources:
        limits:
          memory: 128M
  plane-db:
    command: ["postgres", "-c", "max_connections=80", "-c", "shared_buffers=64MB", "-c", "work_mem=4MB"]
    deploy:
      resources:
        limits:
          memory: 320M
  plane-redis:
    command: ["valkey-server", "--save", "", "--appendonly", "no", "--maxmemory", "64mb", "--maxmemory-policy", "allkeys-lru"]
    deploy:
      resources:
        limits:
          memory: 96M
  plane-mq:
    volumes:
      - "./rabbitmq.production.conf:/etc/rabbitmq/conf.d/90-plane-memory.conf:ro"
    deploy:
      resources:
        limits:
          memory: 384M
  plane-minio:
    deploy:
      resources:
        limits:
          memory: 256M
EOF

"${compose[@]}" config --quiet
if [[ "$BUILD" -eq 1 ]]; then
  # Build one service at a time to limit peak memory on small hosts.
  for service in api web admin space live proxy; do
    for attempt in 1 2 3; do
      if "${compose[@]}" build "$service"; then
        break
      fi
      if [[ "$attempt" -eq 3 ]]; then
        echo "Failed to build $service after $attempt attempts." >&2
        exit 1
      fi
      echo "Retrying the $service build in $((attempt * 10)) seconds..." >&2
      sleep "$((attempt * 10))"
    done
  done
fi
"${compose[@]}" up -d plane-db plane-redis plane-mq plane-minio
# Take a private, verified logical backup before applying schema changes.
backup_dir="$DEPLOY_DIR/backups"
backup_path=$(
  umask 077
  mkdir -p "$backup_dir"
  mktemp "$backup_dir/plane-pre-migration-$(date -u +%Y%m%dT%H%M%SZ).XXXXXX.dump"
)
if ! "${compose[@]}" exec -T plane-db sh -ec '
  for attempt in $(seq 1 30); do
    if pg_isready -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"; then
      exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"
    fi
    sleep 2
  done
  echo "PostgreSQL was not ready for the pre-migration backup." >&2
  exit 1
' </dev/null >"$backup_path" ||
   ! "${compose[@]}" exec -T plane-db pg_restore --list <"$backup_path" >/dev/null; then
  rm -f -- "$backup_path"
  echo "Pre-migration backup failed." >&2
  exit 1
fi
echo "Pre-migration backup: $backup_path"

# Initialize/update the schema on this server's database only.
"${compose[@]}" run --rm --no-deps -T migrator </dev/null
"${compose[@]}" up -d api
echo "Waiting for the API container before starting web and proxy..."
api_ready=0
for _ in $(seq 1 60); do
  if "${compose[@]}" exec -T api python -c 'import os, urllib.request; urllib.request.urlopen("http://127.0.0.1:" + os.getenv("PORT", "8000") + "/api/instances/", timeout=3).close()' </dev/null >/dev/null 2>&1; then
    api_ready=1
    break
  fi
  sleep 2
done
if [[ "$api_ready" -ne 1 ]]; then
  echo "API did not become ready inside its container:" >&2
  "${compose[@]}" logs --tail 40 api >&2 || true
  exit 1
fi

"${compose[@]}" up -d web admin space worker beat-worker live proxy

echo "Waiting for the instance API on the web and API ports..."
ready=0
for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 "http://127.0.0.1:${WEB_PORT}/api/instances/" >/dev/null 2>&1 &&
     curl -fsS --max-time 5 "http://127.0.0.1:${API_PORT}/api/instances/" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done

if [[ "$ready" -ne 1 ]]; then
  echo "API did not become ready. Recent proxy and API logs:" >&2
  "${compose[@]}" logs --tail 40 proxy api >&2 || true
  exit 1
fi

curl -fsS --max-time 10 -o /dev/null "http://127.0.0.1:${WEB_PORT}/"
curl -fsS --max-time 10 -o /dev/null "http://127.0.0.1:${ADMIN_PORT}/god-mode/"
if [[ -n "$PUBLIC_HTTPS_URL" ]]; then
  echo "Checking the HTTPS site and its instance API..."
  public_host="${PUBLIC_HTTPS_URL#https://}"
  https_ready=0
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 5 --resolve "${public_host}:443:127.0.0.1" "$PUBLIC_HTTPS_URL/" >/dev/null 2>&1 &&
       curl -fsS --max-time 5 --resolve "${public_host}:443:127.0.0.1" "$PUBLIC_HTTPS_URL/api/instances/" >/dev/null 2>&1; then
      https_ready=1
      break
    fi
    sleep 2
  done
  if [[ "$https_ready" -ne 1 ]]; then
    echo "HTTPS failed its checks. Recent proxy logs:" >&2
    "${compose[@]}" logs --tail 40 proxy >&2 || true
    exit 1
  fi
  WEB_URL="$PUBLIC_HTTPS_URL"
  ADMIN_URL="$PUBLIC_HTTPS_URL"
  API_URL="$PUBLIC_HTTPS_URL"
fi
echo "Plane is up."
echo "  App:   ${WEB_URL}/"
echo "  Admin: ${ADMIN_URL}/god-mode/"
echo "  API:   ${API_URL}/api/"
