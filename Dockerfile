FROM python:3.12-slim
ENV HOST=0.0.0.0 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
RUN useradd --create-home --uid 10001 rapidalert
COPY requirements.txt requirements-phasenet.txt ./
ARG INSTALL_PHASENET=0
RUN pip install -r requirements.txt && if [ "$INSTALL_PHASENET" = "1" ]; then pip install --index-url https://download.pytorch.org/whl/cpu torch && pip install -r requirements-phasenet.txt; fi
COPY . .
USER rapidalert
EXPOSE 8000
CMD ["python", "server.py"]
