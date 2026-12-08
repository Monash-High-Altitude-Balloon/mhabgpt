FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 10002 mhabbot \
    && useradd --uid 10002 --gid 10002 --create-home mhabbot

# Runtime contract with the sidecar is JSON over the documented Compose URL;
# the request/response models are pinned from drive-search in CI tests, so the
# image needs only the bot's own locked dependencies. The model gateway is a
# plain OpenAI-compatible HTTP API, so no extra runtime is baked in.
COPY slack-bot/requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock

COPY slack-bot/src /opt/mhab-slack-bot
ENV PYTHONPATH=/opt/mhab-slack-bot

USER 10002:10002
WORKDIR /home/mhabbot
CMD ["python", "-m", "mhab_slack_bot"]
