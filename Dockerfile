FROM docker:29.10.2-cli@sha256:4cf22539cacb26333bd510cad57bc7fa0ba28831518ffdaab6e7617c7d0d96e7 AS docker_cli
FROM golang:1.27.5-bookworm@sha256:d4287285014a0f2664e06158c254c19ac707abbdc2120e66cf6a5b6b6d29ed8f AS compose_security
WORKDIR /src
ADD --checksum=sha256:2293b570f258dfc6e38e0bfdd3fa0e710324a7cf0449994304b524af8fb4f06c https://codeload.github.com/docker/compose/tar.gz/6cbc19a3fd59e305fb814dca4d854a4fb67d2941 /compose-source.tar.gz
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
RUN tar -xzf /compose-source.tar.gz --strip-components=1 -C /src \
    && go mod edit -require=golang.org/x/net@v0.64.0 \
    && go mod edit -require=github.com/containerd/containerd/v2@v2.4.2 \
    && go mod edit -require=github.com/klauspost/compress@v1.20.2 \
    && go build -mod=mod -trimpath -ldflags '-w -X github.com/docker/compose/v5/internal.Version=v5.6.1-mcj.5' -o /out/docker-compose ./cmd \
    && test "$(go list -mod=mod -m -f '{{.Version}}' github.com/containerd/containerd/v2)" = v2.4.2 \
    && test "$(go list -mod=mod -m -f '{{.Version}}' golang.org/x/net)" = v0.64.0 \
    && test "$(go list -mod=mod -m -f '{{.Version}}' github.com/klauspost/compress)" = v1.20.2 \
    && go list -mod=mod -deps ./cmd > /out/docker-compose-packages.txt \
    && go list -mod=mod -m all > /out/docker-compose-modules.txt \
    && go version -m /out/docker-compose > /out/docker-compose-build.txt \
    && mkdir -p /out/docker-compose-licenses \
    && find /go/pkg/mod -type f \( -iname 'license*' -o -iname 'copying*' -o -iname 'notice*' -o -iname 'copyright*' \) -exec cp --parents '{}' /out/docker-compose-licenses/ \;
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG APP_VERSION=1.0.3
ARG BUILD_REVISION=unknown
ARG BUILD_CREATED=unknown
ARG OPENSSL_MINIMUM=3.5.10-1~deb13u1
LABEL org.opencontainers.image.title="MCJ Manager" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${BUILD_REVISION}" \
      org.opencontainers.image.created="${BUILD_CREATED}" \
      org.opencontainers.image.authors="Roman Glos" \
      org.opencontainers.image.description="Minecraft Java server management for UGREEN NAS. Independent project." \
      org.opencontainers.image.source="https://github.com/Railsimulatornet/UGREEN-NAS-Minecraft-Java-Manager" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
WORKDIR /opt/mcj
RUN set -eu; \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources; \
    set --; \
    for minimum in apt=3.0.4 libapt-pkg7.0=3.0.4 libzstd1=1.5.7+dfsg-1+deb13u1 zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 passwd=1:4.17.5-0+deb13u1; do \
        package="${minimum%%=*}"; version="${minimum#*=}"; \
        installed="$(dpkg-query -W -f='${Version}' "$package")"; \
        dpkg --validate-version "$installed"; \
        if dpkg --compare-versions "$installed" ge "$version"; then continue; fi; \
        dpkg --compare-versions "$installed" lt "$version"; \
        set -- "$@" "$minimum"; \
    done; \
    if [ -n "${OPENSSL_MINIMUM:-}" ]; then \
        dpkg --validate-version "$OPENSSL_MINIMUM"; \
        for package in libssl3t64 openssl openssl-provider-legacy; do \
            installed="$(dpkg-query -W -f='${Version}' "$package")"; \
            dpkg --validate-version "$installed"; \
            if dpkg --compare-versions "$installed" ge "$OPENSSL_MINIMUM"; then continue; fi; \
            set -- "$@" "$package=$OPENSSL_MINIMUM"; \
        done; \
    fi; \
    if [ "$#" -gt 0 ]; then \
        apt-get -o Acquire::Retries=0 update; \
        apt-get -o Acquire::Retries=0 install --only-upgrade --no-install-recommends -y "$@"; \
    fi; \
    rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/mcj/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check --upgrade pip==26.2.0 \
    && pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && pip check \
    && pip uninstall --yes pip \
    && python -c "import shutil,sysconfig; shutil.rmtree(sysconfig.get_path('stdlib')+'/ensurepip')" \
    && useradd --no-create-home --uid 1009 --gid 10 --shell /usr/sbin/nologin mcj
COPY --chown=0:10 mcj /opt/mcj/mcj
COPY --chown=0:10 start-game.sh /opt/mcj/start-game.sh
COPY --chown=0:10 tools /opt/mcj/tools
COPY --chown=0:10 deploy /opt/mcj/deploy
COPY --chown=0:10 artifacts /opt/mcj/artifacts
COPY --chown=0:10 compose.yaml .dockerignore Dockerfile NOTICE.txt LICENSE /opt/mcj/
COPY --chown=0:10 licenses /opt/mcj/licenses
COPY --from=docker_cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=compose_security /out/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY --from=compose_security /src/LICENSE /opt/mcj/licenses/docker-compose-LICENSE
COPY --from=compose_security /out/docker-compose-packages.txt /opt/mcj/licenses/docker-compose-packages.txt
COPY --from=compose_security /out/docker-compose-modules.txt /opt/mcj/licenses/docker-compose-modules.txt
COPY --from=compose_security /out/docker-compose-build.txt /opt/mcj/licenses/docker-compose-build.txt
COPY --from=compose_security /out/docker-compose-licenses /opt/mcj/licenses/docker-compose-dependencies
RUN chmod -R a+rX /opt/mcj
USER 1009:10
RUN python -c "import mcj, mcj.web; from mcj.application_update import template; assert 'application-update' in template()"
RUN docker compose version
CMD ["uvicorn","mcj.entry:app","--host","0.0.0.0","--port","8090","--no-access-log","--no-proxy-headers"]
