# The service uses only the Python standard library, so the image installs nothing.
FROM python:3.13-slim

WORKDIR /app
COPY assistant_tools ./assistant_tools
COPY data ./data

# Run as an unprivileged user. It owns /app because actions_log.jsonl is written there.
RUN useradd --create-home --uid 10001 app && chown app /app
USER app

ENV HOST=0.0.0.0 \
    PORT=8000 \
    PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "assistant_tools"]
