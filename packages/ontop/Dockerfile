# Ontop as a SPARQL-to-SQL translator for Athena. For each project it reads the published
# mapping, ontology and database metadata of the active knowledge version (router.py
# keeps one Ontop process per project); it never connects to the
# database: it is asked only to reformulate. The Trino driver stands in for Athena's,
# because it opens connections without contacting a server (Athena's driver calls AWS
# on connect); the SQL is written with Ontop's Athena factories (see entrypoint.sh).
# The base by digest and each download by its SHA-256: a build takes what was reviewed.
# The Trino driver's is Maven Central's own (.jar.sha256); Ontop publishes none, so its is
# the release's as downloaded when the version was chosen (2026-09-30).
FROM eclipse-temurin:21-jre-jammy@sha256:e9aaf73145bbd1f9f6ec7f6867dd75a44f34b1a6c32a813504bf4129be2d09d7

ARG ONTOP_VERSION=5.5.0
ARG ONTOP_SHA256=430dff312e68e8ad41d26e6113160ca2365c28c4fe911926193000a33299458f
ARG TRINO_JDBC_VERSION=483
ARG TRINO_JDBC_SHA256=518062369fdfa937b35f11aa45276daa31cccaaad3c8c05eb51e674e23a419e3

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl unzip awscli \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/ontop
RUN curl -fsSL -o ontop.zip \
      "https://github.com/ontop/ontop/releases/download/ontop-${ONTOP_VERSION}/ontop-cli-${ONTOP_VERSION}.zip" \
 && echo "${ONTOP_SHA256}  ontop.zip" | sha256sum -c - \
 && unzip -q ontop.zip && rm ontop.zip \
 && curl -fsSL -o jdbc/trino-jdbc.jar \
      "https://repo1.maven.org/maven2/io/trino/trino-jdbc/${TRINO_JDBC_VERSION}/trino-jdbc-${TRINO_JDBC_VERSION}.jar" \
 && echo "${TRINO_JDBC_SHA256}  jdbc/trino-jdbc.jar" | sha256sum -c -

COPY entrypoint.sh router.py /opt/ontop/
EXPOSE 8080
ENTRYPOINT ["/opt/ontop/entrypoint.sh"]
