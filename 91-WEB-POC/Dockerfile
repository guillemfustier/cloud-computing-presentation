# The cloud console (../92-CLOUD-CONSOLE, React) built to static files, served by this app at /console/
FROM node:22-slim AS console
WORKDIR /console
COPY --from=console-src package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY --from=console-src . .
RUN npx vite build --base /console/

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY static/ static/
COPY --from=console /console/dist static/console/
USER nobody
EXPOSE 8090
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8090", "--proxy-headers"]
