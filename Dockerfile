FROM python:3.12-slim
WORKDIR /app
COPY resilab/ /app/resilab/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8080
CMD ["python", "-m", "resilab.service"]
