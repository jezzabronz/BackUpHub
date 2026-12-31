FROM restic/restic:0.18.0 AS restic
FROM restic/rest-server:0.14.0 AS restserver

FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends rsync btrfs-progs openssh-client ca-certificates tini \
 && rm -rf /var/lib/apt/lists/*
COPY --from=restic /usr/bin/restic /usr/local/bin/restic
COPY --from=restserver /usr/bin/rest-server /usr/local/bin/rest-server
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "app"]
