FROM docker.io/owntone/owntone:latest

RUN apk add --no-cache jq

COPY run.sh /usr/local/bin/owntone-poc-start
COPY turntable.m3u /srv/media/turntable.m3u

RUN chmod 0755 /usr/local/bin/owntone-poc-start

ENTRYPOINT ["/usr/local/bin/owntone-poc-start"]
