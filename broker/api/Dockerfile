FROM node:22-alpine AS swagger
WORKDIR /swagger
RUN npm install --ignore-scripts --no-audit --no-fund --no-save swagger-ui-dist@5.30.2

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=swagger /swagger/node_modules/swagger-ui-dist/swagger-ui-bundle.js \
    /swagger/node_modules/swagger-ui-dist/swagger-ui.css \
    /swagger/node_modules/swagger-ui-dist/favicon-32x32.png ./swagger/
COPY parqueadero_api.py .
CMD ["uvicorn", "parqueadero_api:app", "--host", "0.0.0.0", "--port", "8000"]
