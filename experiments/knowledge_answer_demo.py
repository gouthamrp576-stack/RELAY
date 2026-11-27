"""Run the retrieval-augmented answer workflow."""

import argparse
import json

from openai import APIConnectionError, APIStatusError, APITimeoutError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_engine
from backend.app.knowledge_answering import answer_question
from backend.app.knowledge_retrieval import KnowledgeSearchRequest


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument("--query", required=True)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--source-key", default=None)
    parser.add_argument(
        "--include-synthetic",
        action="store_true",
    )

    args = parser.parse_args()

    request = KnowledgeSearchRequest(
        query=args.query,
        top_k=args.top_k,
        source_key=args.source_key,
        include_synthetic=args.include_synthetic,
    )

    result = answer_question(request, get_engine())

    print("STATUS:", result["status"])
    print()
    print("ANSWER")
    print(result["answer"])
    print()
    print("FULL RESULT")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print()
    print("No donation was saved, confirmed, allocated, or scheduled.")


if __name__ == "__main__":
    try:
        main()
    except APITimeoutError:
        raise SystemExit("FAIL: An OpenAI request timed out.")
    except APIConnectionError:
        raise SystemExit("FAIL: Could not connect to OpenAI.")
    except APIStatusError as error:
        raise SystemExit(
            f"FAIL: OpenAI returned HTTP {error.status_code}."
        )
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: Database retrieval failed. "
            "Check database connectivity and migrations."
        )
    except ValueError as error:
        raise SystemExit(f"FAIL: {error}")