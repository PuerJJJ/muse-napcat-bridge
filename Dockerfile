FROM python:3.12-slim
RUN pip install --no-cache-dir websockets==14.1
COPY bridge.py /app/bridge.py
CMD ["python", "-u", "/app/bridge.py"]
