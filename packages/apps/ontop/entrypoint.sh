#!/usr/bin/env bash
# Deployed (KNORIA_TABLE_NAME set): the router serves every project, one Ontop process
# per project's active knowledge version, started on demand (router.py). Local runs:
# one version mounted at /knowledge, with ONTOP_DEV_MODE=true (as the stack sets it), or
# /ontop/reformulate is not served (404).
set -euo pipefail
if [[ -n "${KNORIA_TABLE_NAME:-}" ]]; then
  exec python3.12 /opt/ontop/router.py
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
