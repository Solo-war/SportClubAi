# Shared Python service image. Build the verifier with INSTALL_ONTOLOGY=true so
# it reuses this catalog dependency layer instead of compiling Owlready2 twice.
FROM python:3.12-slim AS app
WORKDIR /app
COPY backend/pyproject.toml /tmp/project/pyproject.toml
RUN pip install --no-cache-dir /tmp/project
ARG INSTALL_ONTOLOGY=false
RUN if [ "$INSTALL_ONTOLOGY" = "true" ]; then pip install --no-cache-dir '/tmp/project[catalog]'; fi
ARG INSTALL_ENGAGEMENT=false
RUN if [ "$INSTALL_ENGAGEMENT" = "true" ]; then pip install --no-cache-dir '/tmp/project[engagement]'; fi
COPY backend /app/backend
COPY AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl /app/ontology/sports_club_ai_v2_2.owl

# Offline Pellet verification only; Java is not included in the application image.
FROM eclipse-temurin:25-jre@sha256:dfc3c9a1ed9f76349636383b3d207457dbf79738a392d6318a02a4f893931658 AS java25
FROM app AS ontology-verifier
COPY --from=java25 /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="${JAVA_HOME}/bin:${PATH}"
RUN pip install --no-cache-dir 'pytest>=8,<10' 'httpx>=0.28,<1'

# Keep the default target as the Java-free runtime image used by Compose.
FROM app AS ml-trainer
RUN pip install --no-cache-dir '/tmp/project[ml]'

FROM app AS runtime
