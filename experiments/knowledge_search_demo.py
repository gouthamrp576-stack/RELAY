"""Run a knowledge search from the command line."""

import argparse
import json

from openai import APIConnectionError, APIStatusError, APITimeoutError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_engine
from backend.app.knowledge_retrieval import (
    KnowledgeSearchRequest,
    search_knowledge,
)


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--query",
        required=True,
        help="Question used to search the knowledge documents.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=3,
        help="Maximum number of passages to return, from 1 to 10.",
    )
    parser.add_argument(
        "--include-synthetic",
        action="store_true",
        help="Include explicitly labelled synthetic documents.",
    )
    parser.add_argument(
        "--source-key",
        default=None,
        help="Optionally restrict the search to one source.",
    )

    args = parser.parse_args()

    request = KnowledgeSearchRequest(
        query=args.query,
        top_k=args.top_k,
        include_synthetic=args.include_synthetic,
        source_key=args.source_key,
    )

    result = search_knowledge(request, get_engine())

    print(json.dumps(result, indent=2, ensure_ascii=False))
    print()
    print("Retrieved passages only. No answer or donation action was generated.")


if __name__ == "__main__":
    try:
        main()
    except APITimeoutError:
        raise SystemExit("FAIL: The query embedding request timed out.")
    except APIConnectionError:
        raise SystemExit("FAIL: Could not connect to the embedding API.")
    except APIStatusError as error:
        raise SystemExit(
            f"FAIL: The embedding API returned HTTP {error.status_code}."
        )
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: Knowledge search failed. Check database connectivity "
            "and migrations."
        )
    except ValueError as error:
        raise SystemExit(f"FAIL: {error}")