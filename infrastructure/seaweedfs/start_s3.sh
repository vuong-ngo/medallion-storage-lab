#!/bin/sh
set -eu

ACCESS_KEY="${S3_ACCESS_KEY:-replace_with_s3_access_key}"
SECRET_KEY="${S3_SECRET_KEY:-replace_with_s3_secret_key}"
CONFIG_PATH="/tmp/s3.json"

umask 077
cat > "$CONFIG_PATH" <<EOF
{
  "identities": [
    {
      "name": "lakehouse-admin",
      "credentials": [
        {
          "accessKey": "${ACCESS_KEY}",
          "secretKey": "${SECRET_KEY}"
        }
      ],
      "actions": [
        "Admin",
        "Read",
        "List",
        "Tagging",
        "Write"
      ]
    }
  ]
}
EOF

exec weed s3 \
  -filer=seaweed-filer:8888 \
  -ip.bind=0.0.0.0 \
  -port=8333 \
  -config="$CONFIG_PATH" \
  -metricsPort=9327
