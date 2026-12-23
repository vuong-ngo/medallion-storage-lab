#!/bin/sh
set -eu

MASTER="seaweed-master:9333"
FILER="seaweed-filer:8888"

wait_http() {
  url="$1"
  label="$2"
  attempt=1
  max_attempts=60

  while [ "$attempt" -le "$max_attempts" ]; do
    if wget -qO- "$url" >/dev/null 2>&1; then
      echo "[init] ${label} is ready."
      return 0
    fi
    attempt=$((attempt + 1))
    sleep 1
  done

  echo "[init] ERROR: Timed out waiting for ${label} (${url})." >&2
  return 1
}

configure_prefix() {
  prefix="$1"
  disk="$2"
  rack="$3"
  echo "[init] Configuring ${prefix} -> disk=${disk}, rack=${rack}"
  printf 'fs.configure -locationPrefix=%s -disk=%s -rack=%s -replication=000 -volumeGrowthCount=2 -apply\n' \
    "$prefix" "$disk" "$rack" | weed shell -master="$MASTER" -filer="$FILER"
}

ensure_bucket() {
  bucket="$1"
  output="$(printf 's3.bucket.create -name %s\n' "$bucket" | weed shell -master="$MASTER" -filer="$FILER" 2>&1 || true)"
  echo "$output"
  case "$output" in
    *"already exists"* | *"created bucket"* | *"Bucket"* | "")
      return 0
      ;;
  esac
  if printf '%s\n' "$output" | grep -qiE 'error|failed'; then
    echo "[init] ERROR: Failed to create bucket ${bucket}" >&2
    return 1
  fi
  return 0
}

wait_http "http://${MASTER}/cluster/status" "seaweed-master"
wait_http "http://${FILER}/" "seaweed-filer"
wait_http "http://seaweed-vol-hot:8081/status" "seaweed-vol-hot"
wait_http "http://seaweed-vol-warm:8082/status" "seaweed-vol-warm"
wait_http "http://seaweed-vol-cold:8083/status" "seaweed-vol-cold"

# Route Medallion buckets to Hot (SSD), Warm (HDD), and Cold (cold) tiers.
# Note: Do not pass -collection= for S3 buckets in fs.configure.
configure_prefix "/buckets/lakehouse-bronze/" "ssd" "hot-nvme"
configure_prefix "/buckets/lakehouse-silver/" "ssd" "hot-nvme"
configure_prefix "/buckets/lakehouse-quarantine/" "ssd" "hot-nvme"
configure_prefix "/buckets/lakehouse-gold/" "ssd" "hot-nvme"
configure_prefix "/buckets/tier-warm/" "hdd" "warm-hdd"
configure_prefix "/buckets/tier-cold/" "cold" "cold-archive"

for bucket in \
  lakehouse-bronze \
  lakehouse-silver \
  lakehouse-quarantine \
  lakehouse-gold \
  tier-warm \
  tier-cold
do
  ensure_bucket "$bucket"
done

echo "[init] Active fs.configure rules:"
printf 'fs.configure\n' | weed shell -master="$MASTER" -filer="$FILER"

echo "[init] Active S3 buckets:"
printf 's3.bucket.list\n' | weed shell -master="$MASTER" -filer="$FILER"

echo "[init] SeaweedFS 3-tier initialization completed."
