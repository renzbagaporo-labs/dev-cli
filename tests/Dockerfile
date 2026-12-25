# What dev's tests need: the tools dev runs, Chromium for its page, the herdr-core herdr-core.json pins, and in
# /cdn/<host>/<path> the files of cdn.sha512, which the tests give Chromium for https://<host>/<path>.
# tests/container.sh builds it and runs the tests in it.
FROM debian:trixie
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bash bash-completion ca-certificates chromium curl fzf git procps python3 tmux \
 && rm -rf /var/lib/apt/lists/*
COPY herdr-core.json /tmp/herdr-core.json
RUN set -eu; \
    target="linux-$(uname -m)"; \
    pin() { python3 -c 'import json,sys; d=json.load(open("/tmp/herdr-core.json")); print(eval(sys.argv[1]))' "$1"; }; \
    curl -fsSL -o /tmp/hc.tar.gz "$(pin 'd["releases"]')/$(pin 'd["version"]')/herdr-core-$target.tar.gz"; \
    echo "$(pin "d['sha256']['$target']")  /tmp/hc.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/hc.tar.gz -C /usr/local/bin herdr-core; \
    rm /tmp/hc.tar.gz /tmp/herdr-core.json
COPY tests/cdn.sha512 /tmp/cdn.sha512
RUN set -eu; mkdir /cdn; cd /cdn; \
    while read -r _ file; do curl -fsSL --create-dirs -o "$file" "https://$file"; done < /tmp/cdn.sha512; \
    sha512sum -c --quiet /tmp/cdn.sha512; chmod -R a+rX /cdn; \
    rm /tmp/cdn.sha512
RUN useradd --create-home --shell /bin/bash tester
USER tester
WORKDIR /repo
