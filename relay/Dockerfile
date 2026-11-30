FROM python:3.12-slim
RUN pip install --no-cache-dir "cryptography>=42"
COPY divan_relay.py /divan_relay.py
USER nobody
EXPOSE 8793
ENTRYPOINT ["python", "/divan_relay.py"]
