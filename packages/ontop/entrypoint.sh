#!/usr/bin/env bash
# Serves one knowledge version from /knowledge. With KNORIA_PROJECT_ID set, that is the
# project's active version, read from the pointer in DynamoDB and copied from S3;
# otherwise whatever is mounted there (local runs). A new version needs a restart.
set -euo pipefail
mkdir -p /knowledge
if [[ -n "${KNORIA_PROJECT_ID:-}" ]]; then
  version=$(aws dynamodb get-item --table-name "$KNORIA_TABLE_NAME" \
    --key "{\"PK\":{\"S\":\"PROJECT#$KNORIA_PROJECT_ID\"},\"SK\":{\"S\":\"KNOWLEDGE#active\"}}" \
    --query Item.version.N --output text)
  prefix="s3://$KNORIA_ARTIFACT_BUCKET/projects/$KNORIA_PROJECT_ID/knowledge/v$(printf %04d "$version")"
  echo "serving knowledge version $version from $prefix"
  for file in mapping.ttl ontology.ttl ontop-metadata.json; do
    aws s3 cp --only-show-errors "$prefix/$file" "/knowledge/$file"
  done
fi
# Athena engine 3 is Trino. The driver never connects; the factories make the SQL Athena's.
cat > /knowledge/ontop.properties <<PROPERTIES
jdbc.url = jdbc:trino://translate-only:1/awsdatacatalog
jdbc.driver = io.trino.jdbc.TrinoDriver
jdbc.user = translate-only
# A pooled connection is never used, and validating one would try to reach the server.
jdbc.pool.keepAlive = false
io.trino.jdbc.TrinoDriver-symbolFactory = it.unibz.inf.ontop.model.term.functionsymbol.db.impl.AthenaDBFunctionSymbolFactory
io.trino.jdbc.TrinoDriver-typeFactory = it.unibz.inf.ontop.model.type.impl.AthenaDBTypeFactory
io.trino.jdbc.TrinoDriver-serializer = it.unibz.inf.ontop.generation.serializer.impl.TrinoSelectFromWhereSerializer
io.trino.jdbc.TrinoDriver-normalizer = it.unibz.inf.ontop.generation.normalization.impl.OnlyInPresenceOfDistinctProjectOrderByTermsNormalizer
PROPERTIES
exec /opt/ontop/ontop endpoint \
  --mapping /knowledge/mapping.ttl \
  --ontology /knowledge/ontology.ttl \
  --db-metadata /knowledge/ontop-metadata.json \
  --properties /knowledge/ontop.properties \
  --lazy --port 8080
