FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# OpenCode CLI (free in-OpenCode model tier). Pinned release binary; checksum
# from the release's SHA256SUMS. glibc>=2.17, bookworm slim satisfies it.
ARG OPENCODE_VERSION=2.4.5
ARG OPENCODE_SHA256=51a439e5522d4dd05c2ac8e97cf3cfddeffdc3d4116f644acb901741d940fdff
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /tmp/opencode.tar.gz \
       "https://github.com/anomalyco/opencode/releases/download/v${OPENCODE_VERSION}/opencode-linux-x64.tar.gz" \
    && echo "${OPENCODE_SHA256}  /tmp/opencode.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/opencode.tar.gz -C /usr/local/bin opencode \
    && chmod +x /usr/local/bin/opencode \
    && rm /tmp/opencode.tar.gz

RUN groupadd --gid 10002 mhabbot \
    && useradd --uid 10002 --gid 10002 --create-home mhabbot

# Runtime contract with the sidecar is JSON over the documented Compose URL;
# the request/response models are pinned from drive-search in CI tests, so the
# image needs only the bot's own locked dependencies.
COPY slack-bot/requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock

# The mhab-chat agent (custom system prompt, session shape kept coding-like
# so the free tier does not rate-limit it) gives the CLI a plain
# chat-completion feel; OpenCode discovers it from the working directory.
COPY slack-bot/opencode /home/mhabbot/.opencode

COPY slack-bot/src /opt/mhab-slack-bot
ENV PYTHONPATH=/opt/mhab-slack-bot

USER 10002:10002
WORKDIR /home/mhabbot
CMD ["python", "-m", "mhab_slack_bot"]
