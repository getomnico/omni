FROM rust:1.91-slim-bookworm AS builder

RUN apt-get update && apt-get install -y \
    pkg-config \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

RUN cargo install sqlx-cli --version 0.8.6 --locked --no-default-features --features native-tls,postgres

FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y \
    ca-certificates \
    libssl3 \
    jq \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local/cargo/bin/sqlx /usr/local/bin/sqlx

RUN mkdir /migrations

COPY services/migrations/*.sql ./migrations/
COPY services/migrations/run-migrations.sh /usr/local/bin/run-migrations
COPY services/migrations/create-service-login.sh /usr/local/bin/create-service-login
COPY services/migrations/restrict-document-reads.sh /usr/local/bin/restrict-document-reads

RUN chmod +x /usr/local/bin/run-migrations /usr/local/bin/create-service-login \
    /usr/local/bin/restrict-document-reads

CMD ["run-migrations"]
