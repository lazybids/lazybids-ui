# Build from the directory containing both repositories.
FROM node:24-slim AS assets
WORKDIR /build
COPY lazybids-ui/package*.json lazybids-ui/assets.mjs ./
RUN npm ci

FROM python:3.12-slim
WORKDIR /build
COPY lazybids/ ./lazybids/
COPY lazybids-ui/ ./lazybids-ui/
COPY --from=assets /build/lazybids_ui/static/vendor/ ./lazybids-ui/lazybids_ui/static/vendor/
RUN pip install --no-cache-dir ./lazybids ./lazybids-ui
WORKDIR /data
CMD ["uvicorn", "lazybids_ui.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
