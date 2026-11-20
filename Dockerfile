# Public demo image (Render via render.yaml, Hugging Face Spaces, any container host). Read-only: serves ONLY the bundled original
# fictional sample series; no uploads, no model, no keys. The confidential Kuku pack is never in the image.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY hookforge ./hookforge
COPY app ./app
COPY samples ./samples
ENV HOOKFORGE_PUBLIC_DEMO=1 HOOKFORGE_PROVIDER=none PORT=7860
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.server:app --host 0.0.0.0 --port ${PORT}"]
