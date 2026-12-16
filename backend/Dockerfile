# C2: Digest-Pin auf konkretes python:3.11-slim-Image. Reproduzierbare Builds;
# ohne Pin würde ein CI-Rebuild irgendwann eine andere Base bringen.
FROM python:3.11-slim@sha256:233de06753d30d120b1a3ce359d8d3be8bda78524cd8f520c99883bfe33964cf

WORKDIR /app

# System-Abhängigkeiten:
# - curl: Healthchecks
# - libpango/libcairo/libharfbuzz/libgdk-pixbuf: WeasyPrint (PDF-Rendering für Rechnungen)
# - fonts-dejavu-core: Default-Font fuer PDFs
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libharfbuzz0b \
    libcairo2 \
    libgdk-pixbuf-2.0-0 \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Non-root User. UID/GID 1008 == Host-User `ai`, damit ai-owned Bind-Mounts
# (z. B. /ai/logs/nexuspanel) beschreibbar bleiben. Supplementary Group 104
# == Host-Gruppe `docker`, damit der Backend den gemounteten
# /var/run/docker.sock ansprechen kann.
RUN groupadd -g 1008 app \
    && groupadd -g 104 dockersock \
    && useradd -u 1008 -g 1008 -G dockersock -m -s /usr/sbin/nologin app \
    && chown -R app:app /app

USER app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
