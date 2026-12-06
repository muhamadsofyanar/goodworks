FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home goodworks && mkdir -p /app/data && chown goodworks:goodworks /app/data
COPY app.py seed.py start.py ./
COPY templates/ templates/
COPY static/ static/
USER goodworks
EXPOSE 8000
CMD ["python", "start.py"]
