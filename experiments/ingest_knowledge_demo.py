"""Preview or ingest RELAY's synthetic knowledge document."""

import argparse
import json

from openai import APIConnectionError, APIStatusError, APITimeoutError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_engine
from backend.app.knowledge_ingestion import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    PROJECT_ROOT,
    SourceDocument,
    ingest_document,
    split_document,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--write",
        action="store_true",
        help="Call the embedding API and save the document.",
    )
    args = parser.parse_args()

    relative_path = "data/knowledge/synthetic_recipient_policy.md"
    source_path = PROJECT_ROOT / relative_path

    source = SourceDocument(
        source_key="synthetic-recipient-alpha-policy",
        title="Synthetic Recipient Alpha — Donation Acceptance Policy",
        source_uri=relative_path,
        source_version="1.0",
        content_text=source_path.read_text(encoding="utf-8-sig"),
        is_synthetic=True,
    )

    chunks = split_document(source.content_text)

    print("Document:", source.title)
    print("Synthetic:", source.is_synthetic)
    print("Chunks:", len(chunks))
    print("Embedding model:", EMBEDDING_MODEL)
    print("Dimensions:", EMBEDDING_DIMENSIONS)

    if not args.write:
        for chunk in chunks:
            print()
            print(
                f"CHUNK {chunk['chunk_index']} "
                f"({chunk['source_locator']})"
            )
            print(chunk["content_text"])

        print()
        print("Preview only: no API call and no database changes.")
        return

    result = ingest_document(source, get_engine())
    print()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except APITimeoutError:
        raise SystemExit("FAIL: The embedding request timed out.")
    except APIConnectionError:
        raise SystemExit("FAIL: Could not connect to the embedding API.")
    except APIStatusError as error:
        raise SystemExit(
            f"FAIL: The embedding API returned HTTP {error.status_code}."
        )
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: Database operation failed. The save transaction was "
            "not committed. Check database connectivity and migrations."
        )
    except (ValueError, OSError) as error:
        raise SystemExit(f"FAIL: {error}")