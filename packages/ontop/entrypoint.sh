#!/usr/bin/env bash
# Serves the knowledge version in /knowledge. When KNORIA_KNOWLEDGE_PREFIX is set
# (s3://bucket/projects/<p>/knowledge/v0003), that version is copied there first.
set -euo pipefail
mkdir -p /knowledge
if [[ -n "${KNORIA_KNOWLEDGE_PREFIX:-}" ]]; then
  for file in mapping.ttl ontology.ttl ontop-metadata.json; do
    aws s3 cp --only-show-errors "$KNORIA_KNOWLEDGE_PREFIX/$file" "/knowledge/$file"
  done
fi
# Athena engine 3 is Trino. The driver never connects; the factories make the SQL Athena's.
cat > /knowledge/ontop.properties <<PROPERTIES
jdbc.url = jdbc:trino://translate-only:1/awsdatacatalog
jdbc.driver = io.trino.jdbc.TrinoDriver
jdbc.user = translate-only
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
