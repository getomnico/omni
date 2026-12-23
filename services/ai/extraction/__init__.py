"""Text extraction from documents, behind POST /extract.

Extraction runs in worker processes (see `pool`), which import only the
format readers. Keep this file free of imports so starting a worker stays
cheap and does not pull in the rest of the service.
"""
