"""Preview or ingest a reviewed bundle of public-source summaries."""

import argparse
import json

from openai import APIConnectionError, APIStatusError, APITimeoutError
from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_engine
from backend.app.knowledge_ingestion import (
    EMBEDDING_MODEL,
    PROJECT_ROOT,
    SourceDocument,
    ingest_document,
    split_document,
)


DEFAULT_MANIFEST = "data/knowledge/public_sources_2026_11_19.json"


def load_documents(manifest_path):
    raw = json.loads(
        manifest_path.read_text(encoding="utf-8-sig")
    )

    documents = TypeAdapter(list[SourceDocument]).validate_python(raw)

    if not documents:
        raise ValueError("The source bundle is empty.")

    seen = set()

    for document in documents:
        identity = (
            document.source_key,
            document.source_version,
        )

        if identity in seen:
            raise ValueError(
                "The bundle contains a duplicate source and version."
            )

        seen.add(identity)

        if document.is_synthetic:
            raise ValueError(
                "This importer is for public-source documents. "
                "Keep synthetic documents in their separate workflow."
            )

        if not document.source_uri.startswith("https://"):
            raise ValueError(
                "Each public document must include an HTTPS source URL."
            )

        # Validate chunking for every document before any imports begin.
        split_document(document.content_text)

    return documents


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--manifest",
        default=DEFAULT_MANIFEST,
        help="Path to a JSON list of source documents.",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Generate embeddings and save the documents.",
    )

    args = parser.parse_args()

    manifest_path = PROJECT_ROOT / args.manifest
    documents = load_documents(manifest_path)

    print("Embedding model:", EMBEDDING_MODEL)
    print("Documents in bundle:", len(documents))
    print()

    for document in documents:
        print("SOURCE:", document.source_key)
        print("TITLE:", document.title)
        print("URL:", document.source_uri)
        print("VERSION:", document.source_version)
        print("SYNTHETIC:", document.is_synthetic)
        print("CHUNKS:", len(split_document(document.content_text)))
        print()

        if not args.write:
            print(document.content_text)
            print()
            print("-" * 60)

    if not args.write:
        print()
        print("Preview only: no API calls and no database changes.")
        return

    engine = get_engine()

    with engine.connect() as connection:
        database_name = connection.execute(
            text("SELECT current_database()")
        ).scalar_one()

    print("Target database:", database_name)
    print()

    results = []

    # Each document is saved atomically by the existing ingestion service.
    # The entire bundle is not a single transaction.
    for document in documents:
        result = ingest_document(document, engine)

        record = {
            "source_key": document.source_key,
            **result,
        }
        results.append(record)

        print(json.dumps(record, indent=2))
        print()

    print("Completed document imports:", len(results))
    print(
        "New documents remain inactive until reviewed and activated."
    )


if __name__ == "__main__":
    try:
        main()
    except APITimeoutError:
        raise SystemExit("FAIL: An embedding request timed out.")
    except APIConnectionError:
        raise SystemExit("FAIL: Could not reach the embedding provider.")
    except APIStatusError as error:
        raise SystemExit(
            f"FAIL: The embedding provider returned HTTP {error.status_code}."
        )
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: A database operation failed. Earlier successful "
            "document imports may remain saved. Re-running the bundle "
            "will reuse unchanged documents."
        )
    except (ValueError, OSError) as error:
        raise SystemExit(f"FAIL: {error}")