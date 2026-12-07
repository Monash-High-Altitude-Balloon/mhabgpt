ARG OPEN_WEBUI_VERSION=v0.11.4
FROM ghcr.io/open-webui/open-webui:${OPEN_WEBUI_VERSION}

USER root
COPY customizations/apply_branding.py /opt/mhab/apply_branding.py
COPY customizations/configure_drive_grounding.py /opt/mhab/configure_drive_grounding.py
COPY customizations/drive_grounding_filter.py /opt/mhab/drive_grounding_filter.py
COPY VERSION /opt/mhab/VERSION
RUN python /opt/mhab/apply_branding.py /app/backend/open_webui/env.py

WORKDIR /app/backend
