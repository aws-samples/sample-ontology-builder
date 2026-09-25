# Ontop as a SPARQL-to-SQL translator for Athena. For each project it reads the published
# mapping, ontology and database metadata of the active knowledge version (router.py
# keeps one Ontop process per project); it never connects to the
# database: it is asked only to reformulate. The Trino driver stands in for Athena's,
# because it opens connections without contacting a server (Athena's driver calls AWS
# on connect); the SQL is written with Ontop's Athena factories (see entrypoint.sh).
FROM eclipse-temurin:21-jre-jammy

ARG ONTOP_VERSION=5.5.0
ARG TRINO_JDBC_VERSION=483

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl unzip awscli \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/ontop
RUN curl -fsSL -o ontop.zip \
      "https://github.com/ontop/ontop/releases/download/ontop-${ONTOP_VERSION}/ontop-cli-${ONTOP_VERSION}.zip" \
 && unzip -q ontop.zip && rm ontop.zip \
 && curl -fsSL -o jdbc/trino-jdbc.jar \
      "https://repo1.maven.org/maven2/io/trino/trino-jdbc/${TRINO_JDBC_VERSION}/trino-jdbc-${TRINO_JDBC_VERSION}.jar"

COPY entrypoint.sh router.py /opt/ontop/
EXPOSE 8080
ENTRYPOINT ["/opt/ontop/entrypoint.sh"]
