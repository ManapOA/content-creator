FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
ENV CC_DATABASE_PATH=/data/content_creator.db CC_ASSET_DIR=/data/assets
VOLUME ["/data"]
EXPOSE 8000
CMD ["content-creator", "serve", "--host", "0.0.0.0", "--port", "8000"]

