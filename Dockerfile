FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY data data
COPY web web
RUN useradd -m genie && chown genie /srv
USER genie
CMD ["python", "-m", "app.server"]
