FROM python:3.12-slim

WORKDIR /app

ENV SALTBRINE_DB=/data/saltbrine.db
ENV SALTBRINE_PORT=13140
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /data

EXPOSE 13140

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "13140"]