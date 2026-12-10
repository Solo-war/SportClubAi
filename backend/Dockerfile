FROM python:3.12-slim
WORKDIR /app
COPY backend/pyproject.toml /tmp/project/pyproject.toml
RUN pip install --no-cache-dir /tmp/project
ARG INSTALL_ONTOLOGY=false
RUN if [ "$INSTALL_ONTOLOGY" = "true" ]; then pip install --no-cache-dir '/tmp/project[catalog]'; fi
COPY backend /app/backend
COPY AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl /app/ontology/sports_club_ai_v2_2.owl
