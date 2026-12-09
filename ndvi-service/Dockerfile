FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py satellite.py soil_moisture.py ./
COPY models ./models
ENV NDVI_CACHE_DIR=/data/ndvi_cache \
    SOIL_CACHE_DIR=/data/soil_cache
EXPOSE 8001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
