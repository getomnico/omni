"""
Embedding processor for document indexing.

Claims document_embedding tasks, chunks each document, and calls the configured
embedding provider.
"""

import asyncio
import logging
import time

import ulid

from config import EMBEDDING_MAX_MODEL_LEN
from db import (
    Document,
    DocumentsRepository,
    EmbeddingQueueItem,
    EmbeddingQueueRepository,
    EmbeddingsRepository,
    QueueStatus,
    get_db_pool,
)
from processing import Chunker
from state import AppState

from . import Chunk

logger = logging.getLogger(__name__)


# Configuration for online processing
ONLINE_BATCH_SIZE = 10
ONLINE_POLL_INTERVAL = 5  # Seconds to wait when queue is empty
ONLINE_BATCH_DELAY = 0.1  # Seconds to yield between batches when queue has items
PROGRESS_LOG_INTERVAL = 30  # Seconds between progress log lines
MAX_EMBEDDING_RETRIES = 5
LEASE_SECONDS = 900
HEARTBEAT_INTERVAL = 60


class LeaseLost(RuntimeError):
    """The worker no longer owns a task lease."""


class EmbeddingBatchProcessor:
    """Processes document_embedding tasks using the configured provider."""

    def __init__(
        self,
        documents_repo: DocumentsRepository,
        queue_repo: EmbeddingQueueRepository,
        embeddings_repo: EmbeddingsRepository,
        app_state: AppState,
    ):
        self.documents_repo = documents_repo
        self.queue_repo = queue_repo
        self.embeddings_repo = embeddings_repo
        self.app_state = app_state

        self._embedding_semaphore = asyncio.Semaphore(1)

        # Progress tracking (populated at online loop start)
        self._progress_start_time: float | None = None
        self._docs_completed = 0
        self._docs_failed = 0
        self._embeddings_written = 0
        self._embedding_time_ms: float = 0
        self._baseline_completed = 0
        self._baseline_failed = 0
        self._last_progress_log_time: float | None = None

    @property
    def embedding_provider(self):
        return self.app_state.embedding_provider

    @property
    def provider_type(self) -> str:
        return self.app_state.embedding_provider_type or "local"

    @property
    def content_storage(self):
        return self.app_state.content_storage

    async def processing_loop(self):
        """Process queue items using online API calls"""
        logger.info(f"Starting embedding processor for provider: {self.provider_type}")
        recovered = await self.queue_repo.recover_stale_processing_items(300)
        if recovered:
            logger.info("Recovered %d expired embedding task leases", recovered)

        status_counts = await self.queue_repo.get_status_counts()
        self._baseline_completed = status_counts.get(str(QueueStatus.COMPLETED), 0)
        self._baseline_failed = status_counts.get(str(QueueStatus.FAILED), 0)
        pending = status_counts.get(str(QueueStatus.PENDING), 0) + status_counts.get(
            str(QueueStatus.PROCESSING), 0
        )
        logger.info(
            f"Embedding queue: {pending} pending, "
            f"{self._baseline_completed} completed, "
            f"{self._baseline_failed} failed"
        )
        self._progress_start_time = time.time()
        self._last_progress_log_time = self._progress_start_time

        while True:
            try:
                processed_any = await self._process_online_batch()
                # Yield between batches - longer delay when actively processing
                # to allow higher-priority tasks (stream requests) to run
                if processed_any:
                    await asyncio.sleep(ONLINE_BATCH_DELAY)
            except Exception as e:
                logger.error(f"Online processing loop error: {e}", exc_info=True)
                await asyncio.sleep(10)

    async def _process_online_batch(self) -> bool:
        """Process a batch of queue items using online embedding API.

        Returns:
            True if any items were processed, False if queue was empty.
        """
        claim = await self.queue_repo.claim_batch(ONLINE_BATCH_SIZE)
        items: list[EmbeddingQueueItem] = []
        for task in claim.tasks:
            try:
                items.append(EmbeddingQueueItem.from_task(task))
            except ValueError as error:
                logger.error("Invalid embedding task %s: %s", task.id, error)
                await self.queue_repo.mark_failed_with_token(
                    [task.id],
                    claim.claim_token,
                    str(error),
                    retryable=False,
                )
                self._docs_failed += 1

        if not items:
            await asyncio.sleep(ONLINE_POLL_INTERVAL)
            return False

        logger.info(f"Processing {len(items)} documents via online embedding API")
        lease_lost = asyncio.Event()
        active_task_ids = {item.id for item in items}
        heartbeat_task = asyncio.create_task(
            self._heartbeat_claim(items, claim.claim_token, lease_lost, active_task_ids)
        )
        try:
            documents_by_id = await self.documents_repo.get_by_ids(
                [item.document_id for item in items]
            )
            items_to_process = await self._clone_same_content_embeddings(
                items, documents_by_id, claim.claim_token, lease_lost
            )
            active_task_ids.intersection_update(item.id for item in items_to_process)

            for item in items_to_process:
                if lease_lost.is_set():
                    break
                try:
                    await self._process_single_document(
                        item,
                        documents_by_id.get(item.document_id),
                        claim.claim_token,
                        lease_lost,
                    )
                except LeaseLost:
                    logger.warning("Lost lease for embedding task %s", item.id)
                    lease_lost.set()
                except Exception as e:
                    logger.error(
                        f"Failed to process document {item.document_id}: {e}",
                        exc_info=True,
                    )
                    await self.queue_repo.mark_failed_with_token(
                        [item.id], claim.claim_token, str(e)
                    )
                    self._docs_failed += 1
                finally:
                    active_task_ids.discard(item.id)
                    await asyncio.sleep(0)
                    await self._maybe_log_progress()
        finally:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

        return True

    async def _heartbeat_claim(
        self,
        items: list[EmbeddingQueueItem],
        claim_token: str,
        lease_lost: asyncio.Event,
        active_task_ids: set[str],
    ) -> None:
        """Keep active shared leases alive while provider calls run."""
        try:
            while not lease_lost.is_set():
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                for item in items:
                    if item.id not in active_task_ids:
                        continue
                    if not await self.queue_repo.heartbeat(
                        item.id, claim_token, LEASE_SECONDS
                    ):
                        lease_lost.set()
                        return
        except asyncio.CancelledError:
            raise

    async def _clone_same_content_embeddings(
        self,
        items: list[EmbeddingQueueItem],
        documents_by_id: dict[str, Document],
        claim_token: str,
        lease_lost: asyncio.Event,
    ) -> list[EmbeddingQueueItem]:
        docs_with_content = [
            doc for doc in documents_by_id.values() if doc.content_id is not None
        ]
        if not docs_with_content:
            return items

        model_name = self.embedding_provider.get_model_name()
        donor_by_content_id = await self.documents_repo.find_embedded_content_donors(
            list(
                {
                    doc.content_id
                    for doc in docs_with_content
                    if doc.content_id is not None
                }
            ),
            [item.document_id for item in items],
            model_name,
        )
        if not donor_by_content_id:
            return items

        clone_requests: list[tuple[str, str, str]] = []
        item_by_document_id = {item.document_id: item for item in items}
        for doc in docs_with_content:
            donor_id = donor_by_content_id.get(doc.content_id)
            item = item_by_document_id.get(doc.id)
            if donor_id and item:
                clone_requests.append((donor_id, doc.id, item.id))

        if not clone_requests:
            return items

        if lease_lost.is_set():
            raise LeaseLost("embedding lease expired before cloning")
        clone_counts = await self.embeddings_repo.bulk_clone_for_documents(
            clone_requests, model_name, claim_token
        )
        if not clone_counts:
            return items

        self._docs_completed += len(clone_counts)
        self._embeddings_written += sum(clone_counts.values())
        logger.info(
            "Cloned embeddings for %d documents with duplicate content (%d chunks)",
            len(clone_counts),
            sum(clone_counts.values()),
        )

        cloned_document_ids = set(clone_counts.keys())
        return [item for item in items if item.document_id not in cloned_document_ids]

    async def _process_single_document(
        self,
        item: EmbeddingQueueItem,
        doc: Document | None = None,
        claim_token: str | None = None,
        lease_lost: asyncio.Event | None = None,
    ):
        """Process a single document using the embedding provider."""
        if claim_token is None:
            raise ValueError("claim_token is required for embedding processing")
        if lease_lost is not None and lease_lost.is_set():
            raise LeaseLost("embedding lease expired")
        if item.retry_count > 0:
            logger.debug(
                f"Retrying document {item.document_id} (attempt {item.retry_count + 1})"
            )

        # Use semaphore to limit concurrent embedding operations and yield more frequently
        async with self._embedding_semaphore:
            if doc is None:
                doc = await self.documents_repo.get_by_id(
                    item.document_id, user_email=None
                )

            if not doc or not doc.content_id:
                logger.warning(
                    f"Document {item.document_id} has no content_id, skipping"
                )
                await self.queue_repo.mark_failed_with_token(
                    [item.id], claim_token, "Document has no content_id"
                )
                self._docs_failed += 1
                return

            # Cross-source embedding cloning: if another document with the same
            # external_id already has embeddings, clone them instead of
            # regenerating.  This avoids duplicate vectors in the HNSW index
            # for IMAP threads ingested from multiple accounts.
            if doc.external_id and doc.external_id.startswith("imap-thread:"):
                donor_id = await self.documents_repo.find_embedded_duplicate(
                    doc.external_id, item.document_id
                )
                if donor_id:
                    if lease_lost is not None and lease_lost.is_set():
                        raise LeaseLost("embedding lease expired before clone")
                    clone_counts = await self.embeddings_repo.bulk_clone_for_documents(
                        [(donor_id, item.document_id, item.id)],
                        self.embedding_provider.get_model_name(),
                        claim_token,
                    )
                    cloned = clone_counts.get(item.document_id, 0)
                    if cloned > 0:
                        self._docs_completed += 1
                        self._embeddings_written += cloned
                        logger.info(
                            f"Cloned {cloned} embeddings from {donor_id} to {item.document_id} (cross-source dedup)"
                        )
                        return

            content_text = await self.content_storage.get_text(doc.content_id)

            if not content_text or not content_text.strip():
                logger.warning(
                    f"Document {item.document_id} has empty content, skipping"
                )
                await self.queue_repo.mark_failed_with_token(
                    [item.id], claim_token, "Document has empty content"
                )
                self._docs_failed += 1
                return

            # Generate embeddings over sentence-aligned windows of the document.
            # Each window starts and ends at a sentence boundary, so chunk spans
            # produced inside a window never start or end mid-sentence in the
            # source text, and windows do not re-embed overlapping content.
            try:
                window_size = (
                    EMBEDDING_MAX_MODEL_LEN * 3
                )  # TODO: address 3 chars per token assumption here

                all_chunks = []
                for offset, window_end in Chunker.window_spans(
                    content_text, window_size
                ):
                    piece = content_text[offset:window_end]
                    t0 = time.monotonic()
                    chunk_results = await self.embedding_provider.generate_embeddings(
                        text=piece,
                        task="passage",
                        chunk_size=512,
                        chunking_mode="sentence",
                    )
                    elapsed_ms = (time.monotonic() - t0) * 1000
                    n_chunks = len(chunk_results) if chunk_results else 0
                    logger.debug(
                        f"generate_embeddings: {n_chunks} chunks in {elapsed_ms:.0f}ms "
                        f"({len(piece)} chars)"
                    )
                    self._embedding_time_ms += elapsed_ms

                    if chunk_results:
                        for chunk in chunk_results:
                            adjusted_span = (
                                offset + chunk.span[0],
                                offset + chunk.span[1],
                            )
                            all_chunks.append(Chunk(adjusted_span, chunk.embedding))

                chunks = all_chunks

                if not chunks:
                    logger.warning(
                        f"No embeddings generated for document {item.document_id}"
                    )
                    await self.queue_repo.mark_failed_with_token(
                        [item.id], claim_token, "No embeddings generated"
                    )
                    self._docs_failed += 1
                    return

                if lease_lost is not None and lease_lost.is_set():
                    raise LeaseLost("embedding lease expired before vector write")

                embeddings_to_insert = []
                for chunk_idx, chunk in enumerate(chunks):
                    embeddings_to_insert.append(
                        {
                            "id": str(ulid.ULID()),
                            "document_id": item.document_id,
                            "chunk_index": chunk_idx,
                            "chunk_start_offset": chunk.span[0],
                            "chunk_end_offset": chunk.span[1],
                            "embedding": chunk.embedding,
                            "model_name": self.embedding_provider.get_model_name(),
                            "dimensions": len(chunk.embedding),
                        }
                    )

                await self.embeddings_repo.replace_for_document_if_claimed(
                    item.document_id,
                    embeddings_to_insert,
                    item.id,
                    claim_token,
                )

                self._docs_completed += 1
                self._embeddings_written += len(chunks)
                logger.info(
                    f"Processed document {item.document_id}: {len(chunks)} chunks embedded"
                )

            except Exception as e:
                logger.error(
                    f"Embedding generation failed for {item.document_id}: {e}",
                    exc_info=True,
                )
                if isinstance(e, LeaseLost):
                    raise
                await self.queue_repo.mark_failed_with_token(
                    [item.id], claim_token, str(e)
                )
                self._docs_failed += 1

    async def _maybe_log_progress(self):
        """Log embedding progress periodically."""
        if self._last_progress_log_time is None:
            return

        now = time.time()
        if now - self._last_progress_log_time < PROGRESS_LOG_INTERVAL:
            return

        self._last_progress_log_time = now
        pending = await self.queue_repo.get_pending_count(
            max_retries=MAX_EMBEDDING_RETRIES
        )
        total_completed = self._baseline_completed + self._docs_completed
        total_failed = self._baseline_failed + self._docs_failed

        elapsed_min = (now - self._progress_start_time) / 60
        docs_per_min = self._docs_completed / elapsed_min if elapsed_min > 0 else 0
        chunks_per_min = (
            self._embeddings_written / elapsed_min if elapsed_min > 0 else 0
        )

        eta = f"~{pending / docs_per_min:.1f} min" if docs_per_min > 0 else "unknown"
        avg_embed_ms = (
            self._embedding_time_ms / self._docs_completed
            if self._docs_completed > 0
            else 0
        )

        logger.info(
            f"Embedding progress: {pending} pending | "
            f"{total_completed} completed, {total_failed} failed | "
            f"Throughput: {docs_per_min:.1f} docs/min, {chunks_per_min:.0f} chunks/min | "
            f"Avg embed time: {avg_embed_ms:.0f}ms/doc | "
            f"ETA: {eta}"
        )


async def start_batch_processing(app_state: AppState):
    """Start batch processing background tasks.

    The processor reads the current embedding provider and provider type from
    app_state on each iteration, so hot-swapping providers doesn't require a restart.
    """
    if not app_state.embedding_provider:
        logger.warning("No embedding provider configured, skipping batch processing")
        return

    logger.info(
        f"Starting embedding batch processing with provider: {app_state.embedding_provider_type}"
    )

    db_pool = await get_db_pool()

    documents_repo = DocumentsRepository(db_pool)
    queue_repo = EmbeddingQueueRepository(db_pool)
    embeddings_repo = EmbeddingsRepository(db_pool)

    processor = EmbeddingBatchProcessor(
        documents_repo=documents_repo,
        queue_repo=queue_repo,
        embeddings_repo=embeddings_repo,
        app_state=app_state,
    )

    await processor.processing_loop()
