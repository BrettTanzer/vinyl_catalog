ARG BUILD_FROM=python:3.15-slim
FROM $BUILD_FROM

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY vinyl_catalog ./vinyl_catalog
COPY run_addon.py ./

CMD ["python", "-u", "run_addon.py"]
