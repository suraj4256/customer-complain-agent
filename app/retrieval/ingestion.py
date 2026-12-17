import json
import logging
from typing import Any

from app.config import PROJECT_ROOT, settings
from app.retrieval.vector_store import get_vector_store


DATA_DIR = PROJECT_ROOT / "data"

# customers.json isn't here on purpose: account data is looked up directly,
# not searched semantically.
EVIDENCE_FILES = [
    "support_tickets.json",
    "product_docs.json",
    "release_notes.json",
    "known_defects.json",
]

REQUIRED_FIELDS = {"id", "title", "chunk_text", "document_type", "source_id"}

logger = logging.getLogger(__name__)


def load_json_file(filename: str) -> list[dict[str, Any]]:
    file_path = DATA_DIR / filename

    if not file_path.exists():
        raise FileNotFoundError(f"Dataset not found: {file_path}")

    with file_path.open("r", encoding="utf-8") as file:
        records = json.load(file)

    if not isinstance(records, list):
        raise ValueError(f"{filename} must contain a JSON array")

    logger.info("Loaded %s records from %s", len(records), filename)
    return records


def validate_record(record: dict[str, Any]) -> None:
    if not isinstance(record, dict):
        raise ValueError("Record is not a JSON object")

    missing_fields = REQUIRED_FIELDS - record.keys()
    if missing_fields:
        raise ValueError(f"Record is missing fields: {missing_fields}")

    if not record["id"]:
        raise ValueError("Record ID cannot be empty")

    if not record["title"] or not record["chunk_text"]:
        raise ValueError(f"Record {record['id']} has empty searchable text")


def normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    validate_record(record)

    document = {
        "_id": str(record["id"]),
        "title": record["title"],
        "chunk_text": record["chunk_text"],
    }

    # Pinecone metadata filters only work on scalar values, so lists and
    # nested objects are left out.
    for key, value in record.items():
        if key in {"id", "title", "chunk_text"}:
            continue
        if isinstance(value, (str, int, float, bool)):
            document[key] = value

    return document


def prepare_documents() -> list[dict[str, Any]]:
    documents = []
    skipped = 0

    for filename in EVIDENCE_FILES:
        for record in load_json_file(filename):
            # One bad record shouldn't block loading everything else.
            try:
                documents.append(normalize_record(record))
            except (ValueError, TypeError, AttributeError) as exc:
                skipped += 1
                logger.warning("Skipping malformed record in %s: %s", filename, exc)

    if skipped:
        logger.warning("Skipped %s malformed record(s)", skipped)

    # Upsert replaces documents with the same _id, so a duplicate would
    # silently overwrite another record.
    ids = [document["_id"] for document in documents]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate document IDs found in evidence files")

    logger.info("Prepared %s evidence documents", len(documents))
    return documents


def ingest_documents() -> None:
    documents = prepare_documents()
    if not documents:
        logger.warning("No documents to ingest")
        return

    response = get_vector_store().index.documents.upsert(
        namespace=settings.PINECONE_NAMESPACE,
        documents=documents,
    )

    logger.info(
        "Upserted %s documents into namespace '%s'",
        response.upserted_count,
        settings.PINECONE_NAMESPACE,
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    ingest_documents()
