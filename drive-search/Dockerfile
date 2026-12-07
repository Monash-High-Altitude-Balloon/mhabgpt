FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 10001 mhab \
    && useradd --uid 10001 --gid 10001 --create-home mhab \
    && install -d -o mhab -g mhab -m 0700 /var/lib/mhab-drive-search \
    && install -d -o mhab -g mhab -m 0750 /var/cache/mhab-drive-search

COPY drive-search/requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock

COPY drive-search/src /opt/mhab-drive-search
COPY VERSION /opt/mhab-drive-search/VERSION
ENV PYTHONPATH=/opt/mhab-drive-search

USER 10001:10001
WORKDIR /home/mhab
EXPOSE 8091
CMD ["python", "-m", "mhab_drive_search", "serve"]
