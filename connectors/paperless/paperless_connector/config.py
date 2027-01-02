"""Configuration constants for the paperless-ngx connector."""

PAGE_SIZE = 100
# paperless-ngx before 2.19 looks up the permissions of each document separately.
ACCESS_PAGE_SIZE = 250
ACCESS_TIMEOUT_SECONDS = 120.0
MAX_CONTENT_LENGTH = 200_000
CHECKPOINT_INTERVAL = 50
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 1.0
