# One image for every role in the proxy test: proxies, KDC, mock workspace, PAC server and client.
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      squid-openssl apache2-utils krb5-kdc krb5-admin-server krb5-user libgssapi-krb5-2 \
      python3 python3-pip ca-certificates openssl libglib2.0-bin gsettings-desktop-schemas curl \
    && pip install --break-system-packages pyspnego==0.13.0 \
    && rm -rf /var/lib/apt/lists/*
