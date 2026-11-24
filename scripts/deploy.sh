#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export PYTHONDONTWRITEBYTECODE=1

release_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
release_sha="$(basename "$release_dir")"
deploy_root="${DEPLOY_ROOT:-/home/deploy/okoai}"
if [[ ! "$release_sha" =~ ^[a-f0-9]{40}$ || "$release_dir" != "$deploy_root/releases/$release_sha" ]]; then
  echo 'Invalid deployment release directory' >&2
  exit 1
fi
test -r "$deploy_root/shared/production.env"
python3 "$release_dir/scripts/validate_release.py" "$release_dir" > /dev/null
mkdir -p "$deploy_root/state"
exec 9>"$deploy_root/state/deploy.lock"
flock -w 1800 9
python3 "$release_dir/scripts/configure_ml.py" "$deploy_root"

compose=(docker compose --project-name okoai
  --env-file "$deploy_root/shared/production.env"
  --env-file "$release_dir/images/account.env"
  --env-file "$release_dir/images/business-impact.env"
  --env-file "$release_dir/images/news-collector.env")
ml_enabled=false
if [[ -f "$release_dir/images/ml.env" ]]; then
  ml_enabled=true
  compose+=(--env-file "$release_dir/images/ml.env")
fi
integrated=false
if [[ -f "$release_dir/images/product.env" ]]; then
  integrated=true
  python3 "$release_dir/scripts/configure_insight.py" "$deploy_root"
  for group in insight api-gateway product; do
    compose+=(--env-file "$release_dir/images/$group.env")
  done
fi
compose+=(-f "$release_dir/compose.yaml")
health_curl=(--fail --silent --show-error --retry 8 --retry-all-errors --retry-delay 5 --max-time 15)
if [[ -n "${DEPLOY_RUNTIME_DIR:-}" ]]; then
  test -r "$DEPLOY_RUNTIME_DIR/compose.override.yaml"
  source "$DEPLOY_RUNTIME_DIR/public-urls.env"
  : "${DEMO_PUBLIC_URL:?Set DEMO_PUBLIC_URL}" "${API_PUBLIC_URL:?Set API_PUBLIC_URL}" "${AUTH_PUBLIC_URL:?Set AUTH_PUBLIC_URL}"
  compose+=(-f "$DEPLOY_RUNTIME_DIR/compose.override.yaml")
  for public_url in "$DEMO_PUBLIC_URL" "$API_PUBLIC_URL" "$AUTH_PUBLIC_URL"; do
    health_curl+=(--resolve "${public_url#https://}:443:127.0.0.1")
  done
else
  DEMO_PUBLIC_URL=https://demo.alfa-future-hack-okoai.ru
  API_PUBLIC_URL=https://api.alfa-future-hack-okoai.ru
  AUTH_PUBLIC_URL=https://auth.alfa-future-hack-okoai.ru
fi
"${compose[@]}" config --quiet
bootstrap=false
if [[ ! -f "$deploy_root/state/bootstrap.ready" ]]; then
  bootstrap=true
  for source in df_Fid_Uid_link_hack.csv df_Uid_data_hack.csv df_Uid_payment_hack.csv; do
    test -s "$deploy_root/shared/account-source/$source" || { echo "Missing initial dataset: $source" >&2; exit 1; }
  done
fi

previous_dir=''
if [[ -L "$deploy_root/current" ]]; then previous_dir="$(readlink -f "$deploy_root/current")"; fi
changed=()
config_changed=false
if [[ -n "$previous_dir" ]]; then
  if ! cmp -s "$release_dir/compose.yaml" "$previous_dir/compose.yaml" || \
     ! diff -qr "$release_dir/gateway" "$previous_dir/gateway" > /dev/null || \
     ! diff -qr "$release_dir/runtime" "$previous_dir/runtime" > /dev/null 2>&1 || \
     ! diff -qr --exclude=__pycache__ --exclude='*.pyc' "$release_dir/scripts" "$previous_dir/scripts" > /dev/null; then
    config_changed=true
  fi
fi
groups=(account business-impact news-collector)
if [[ "$ml_enabled" == true ]]; then
  groups+=(ml)
elif [[ -n "$previous_dir" && -f "$previous_dir/images/ml.env" ]]; then
  echo 'Removing the selected ML image requires a separate decommission procedure' >&2
  exit 1
fi
if [[ "$integrated" == true ]]; then
  groups+=(insight api-gateway product)
  # Проверяем доступ к приватным образам до замены работающих контейнеров.
  "${compose[@]}" pull insight-service api-gateway product-web
fi
for group in "${groups[@]}"; do
  if [[ "$bootstrap" == true || "$config_changed" == true || ! -f "$previous_dir/images/$group.env" ]] || ! cmp -s "$release_dir/images/$group.env" "$previous_dir/images/$group.env"; then
    changed+=("$group")
  fi
done

# Infrastructure/config changes are explicit, and never remove persistent volumes.
apply_infra="${APPLY_INFRA:-false}"
if [[ "$bootstrap" == true || "$config_changed" == true ]]; then apply_infra=true; fi
if [[ "$apply_infra" == true ]]; then
  "${compose[@]}" pull account-db bi-db news-db keycloak-db rabbitmq minio keycloak gateway
  "${compose[@]}" up -d --no-build --wait --wait-timeout 240 account-db bi-db news-db keycloak-db rabbitmq minio
fi

if [[ "$apply_infra" != true && -n "$previous_dir" ]]; then
  minio_changed="$(python3 - "$release_dir" "$previous_dir" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / 'scripts'))
from validate_release import read_group
print(str(read_group(Path(sys.argv[1]), 'account')['MINIO_IMAGE'] != read_group(Path(sys.argv[2]), 'account')['MINIO_IMAGE']).lower())
PY
)"
  if [[ "$minio_changed" == true ]]; then
    "${compose[@]}" pull minio
    "${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 120 minio
  fi
fi

if [[ "$bootstrap" == true ]]; then
  "${compose[@]}" pull account-prepare
  "${compose[@]}" run --rm --no-deps account-prepare
  "${compose[@]}" run --rm --no-deps rabbit-configure
  "${compose[@]}" up -d --no-build --wait --wait-timeout 1200 keycloak
fi

previous_bi_image=''
legacy_bi_commit=b14cccd949eea26ed7743b90a7fe5b1fae912962
if [[ -n "$previous_dir" && -f "$previous_dir/images/business-impact.env" ]] &&
   grep -qx 'BI_COMMIT=8e04708f59be34f6e6dd1be318e2194f364270a4' "$previous_dir/images/business-impact.env" &&
   grep -qx "BI_COMMIT=$legacy_bi_commit" "$release_dir/images/business-impact.env"; then
  previous_bi_image="$(sed -n 's/^BI_IMAGE=//p' "$previous_dir/images/business-impact.env")"
fi

for group in "${changed[@]}"; do
  stop_timeout=35
  case "$group" in
    account) services=(account-api account-outbox account-ai-results); migrate=account-migrate ;;
    business-impact) services=(bi-api bi-ml-results); migrate=bi-migrate ;;
    news-collector) services=(news-api news-cbr news-interfax news-outbox); migrate=news-migrate ;;
    ml) services=(ml); migrate=''; stop_timeout=240 ;;
    insight) services=(insight-service); migrate='' ;;
    api-gateway) services=(api-gateway); migrate='' ;;
    product) services=(product-web); migrate='' ;;
  esac
  if [[ "$integrated" == true && "$group" == account ]]; then
    "${compose[@]}" stop --timeout 35 account-daily
  fi
  if [[ "$group" == insight ]]; then
    "${compose[@]}" up -d --no-build --wait --wait-timeout 120 insight-db
  fi
  if [[ -n "$migrate" ]]; then
    "${compose[@]}" pull "$migrate" "${services[@]}"
  else
    "${compose[@]}" pull "${services[@]}"
  fi
  "${compose[@]}" stop --timeout "$stop_timeout" "${services[@]}"
  if [[ "$group" == business-impact && -n "$previous_bi_image" ]]; then
    if "${compose[@]}" run --rm --no-deps -T --entrypoint python \
         -v "$release_dir/scripts/bi_legacy_snapshot.py:/ops/bi_legacy_snapshot.py:ro" \
         bi-migrate /ops/bi_legacy_snapshot.py downgrade "$release_sha" &&
       "${compose[@]}" run --rm --no-deps "$migrate" &&
       "${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 180 "${services[@]}"; then
      continue
    fi
    BI_IMAGE="$previous_bi_image" "${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 180 "${services[@]}"
    echo 'Legacy BI did not start. The previous image is back and archived data is preserved.' >&2
    exit 1
  fi
  if [[ "$group" == ml ]]; then
    "${compose[@]}" run --rm --no-deps ml-prepare
  elif [[ -n "$migrate" ]]; then
    "${compose[@]}" run --rm --no-deps "$migrate"
  fi
  if [[ "$bootstrap" == true && "$group" == account ]]; then
    "${compose[@]}" run --rm --no-deps account-configure
    "${compose[@]}" run --rm --no-deps account-seed
  fi
  "${compose[@]}" up -d --no-deps --no-build --wait --wait-timeout 180 "${services[@]}"
done
if [[ "$ml_enabled" == true ]]; then
  "${compose[@]}" exec -T ml python /ops/check_ml_ready.py
fi
if [[ "$integrated" == true ]]; then
  "${compose[@]}" up -d --no-deps --no-build account-daily
fi

if [[ "$apply_infra" == true ]]; then
  "${compose[@]}" up -d --no-build --wait --wait-timeout 1200 keycloak
  "${compose[@]}" up -d --no-deps --no-build --force-recreate gateway
fi

for endpoint in \
  "$API_PUBLIC_URL/api/account-service/ready" \
  "$API_PUBLIC_URL/api/business-impact-service/ready" \
  "$API_PUBLIC_URL/api/news-collector-service/ready" \
  "$AUTH_PUBLIC_URL/realms/account-hack/.well-known/openid-configuration"; do
  curl "${health_curl[@]}" "$endpoint" > /dev/null
done
if [[ "$ml_enabled" == true ]]; then
  for resource in health docs openapi.json; do
    curl "${health_curl[@]}" "$API_PUBLIC_URL/api/ml-service/$resource" > /dev/null
  done
fi
if [[ "$integrated" == true ]]; then
  for resource in profile 'api/account-service/auth/users?page_size=1'; do
    curl "${health_curl[@]}" "$DEMO_PUBLIC_URL/$resource" > /dev/null
  done
fi

touch "$deploy_root/state/bootstrap.ready"
if [[ -n "$previous_dir" && "$previous_dir" != "$release_dir" ]]; then
  ln -sfn "$previous_dir" "$deploy_root/previous"
fi
ln -sfn "$release_dir" "$deploy_root/current.next"
python3 -c 'import os,sys; os.replace(sys.argv[1],sys.argv[2])' "$deploy_root/current.next" "$deploy_root/current"
printf 'Deployment %s applied successfully\n' "$release_sha"
