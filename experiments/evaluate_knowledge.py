"""Evaluate retrieval and scoped answers against a versioned question set."""

import argparse
import hashlib
import json
import statistics
import time
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.database import get_engine
from backend.app.knowledge_answering import ANSWER_MODEL, answer_question
from backend.app.knowledge_ingestion import EMBEDDING_MODEL, PROJECT_ROOT
from backend.app.knowledge_retrieval import (
    KnowledgeSearchRequest,
    search_knowledge,
)
from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)


DATASET = PROJECT_ROOT / "data/evaluation/knowledge_cases_v1.json"


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source_key: str
    question: str
    expected_status: Literal["answered", "insufficient_evidence"]
    expected_evidence: str | None
    expected_answer: str


class EvaluationSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite_version: str
    source_version: str
    cases: list[EvaluationCase]


def normalize(value):
    return " ".join(value.casefold().split())


def capture_corpus(engine):
    """Capture active public passages for provenance checks and review."""

    statement = (
        select(KnowledgeChunkRecord, KnowledgeDocumentRecord)
        .join(
            KnowledgeDocumentRecord,
            KnowledgeChunkRecord.document_id
            == KnowledgeDocumentRecord.id,
        )
        .where(
            KnowledgeDocumentRecord.is_active.is_(True),
            KnowledgeDocumentRecord.is_synthetic.is_(False),
            KnowledgeDocumentRecord.embedding_model == EMBEDDING_MODEL,
        )
        .order_by(
            KnowledgeDocumentRecord.source_key,
            KnowledgeDocumentRecord.source_version,
            KnowledgeChunkRecord.chunk_index,
        )
    )

    corpus = {}

    with Session(engine) as session:
        for chunk, document in session.execute(statement):
            citation_id = f"chunk:{chunk.id}"

            corpus[citation_id] = {
                "citation_id": citation_id,
                "document_id": str(document.id),
                "chunk_id": str(chunk.id),
                "source_key": document.source_key,
                "source_version": document.source_version,
                "title": document.title,
                "source_uri": document.source_uri,
                "source_locator": chunk.source_locator,
                "content_sha256": document.content_sha256,
                "content_text": chunk.content_text,
                "is_synthetic": document.is_synthetic,
            }

    return corpus


def validate_suite(suite, corpus):
    if not suite.cases:
        raise ValueError("The evaluation dataset is empty.")

    identifiers = [case.id for case in suite.cases]

    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Evaluation case IDs must be unique.")

    for case in suite.cases:
        passages = [
            passage
            for passage in corpus.values()
            if passage["source_key"] == case.source_key
            and passage["source_version"] == suite.source_version
        ]

        if not passages:
            raise ValueError(
                f"{case.id}: the expected public source version is not active."
            )

        active_versions = {
            passage["source_version"]
            for passage in corpus.values()
            if passage["source_key"] == case.source_key
        }

        if active_versions != {suite.source_version}:
            raise ValueError(
                f"{case.id}: multiple or unexpected source versions are active."
            )

        if case.expected_status == "answered":
            if not case.expected_evidence:
                raise ValueError(f"{case.id}: expected evidence is missing.")

            anchor = normalize(case.expected_evidence)

            if not any(
                anchor in normalize(passage["content_text"])
                for passage in passages
            ):
                raise ValueError(
                    f"{case.id}: expected evidence is not present in a "
                    "stored passage. Review the dataset and source text."
                )


def citation_integrity(answer, corpus):
    """Check provenance and quote presence, not semantic entailment."""

    if answer.get("status") != "answered":
        return None

    sources = answer.get("sources") or []
    claims = answer.get("claims") or []

    if not sources or not claims:
        return False

    lookup = {source["citation_id"]: source for source in sources}

    if len(lookup) != len(sources):
        return False

    fields = (
        "document_id",
        "chunk_id",
        "source_key",
        "source_version",
        "title",
        "source_uri",
        "source_locator",
        "content_sha256",
        "is_synthetic",
    )

    for citation_id, source in lookup.items():
        stored = corpus.get(citation_id)

        if stored is None:
            return False

        if any(source.get(field) != stored[field] for field in fields):
            return False

    for claim in claims:
        evidence_items = claim.get("evidence") or []

        if not evidence_items:
            return False

        for evidence in evidence_items:
            citation_id = evidence.get("citation_id")
            source = lookup.get(citation_id)
            stored = corpus.get(citation_id)

            if source is None or stored is None:
                return False

            if evidence.get("reference") != source.get("reference"):
                return False

            quote = normalize(evidence.get("quote", ""))

            if not quote or quote not in normalize(stored["content_text"]):
                return False

    return True


def rate(items, field):
    passed = sum(item.get(field) is True for item in items)

    return {
        "passed": passed,
        "total": len(items),
        "rate": round(passed / len(items), 4) if items else None,
    }


def summarize(results):
    supported = [
        item for item in results
        if item["expected_status"] == "answered"
    ]
    unsupported = [
        item for item in results
        if item["expected_status"] == "insufficient_evidence"
    ]
    answered = [
        item for item in results
        if item.get("actual_status") == "answered"
    ]
    successful_times = [
        item["total_seconds"]
        for item in results
        if item.get("error") is None
    ]

    return {
        "attempted_cases": len(results),
        "error_cases": sum(
            item.get("error") is not None for item in results
        ),
        "source_hit_at_1": rate(supported, "source_hit_at_1"),
        "source_hit_at_3": rate(supported, "source_hit_at_3"),
        "evidence_hit_at_1": rate(supported, "evidence_hit_at_1"),
        "evidence_hit_at_3": rate(supported, "evidence_hit_at_3"),
        "expected_status_agreement": rate(
            results, "status_matches_expected"
        ),
        "unsupported_question_abstention": rate(
            unsupported, "status_matches_expected"
        ),
        "answered_citation_integrity": rate(
            answered, "citation_integrity_passed"
        ),
        "answered_source_scope": rate(
            answered, "source_scope_passed"
        ),
        "median_successful_case_seconds": (
            round(statistics.median(successful_times), 3)
            if successful_times else None
        ),
        "slowest_successful_case_seconds": (
            round(max(successful_times), 3)
            if successful_times else None
        ),
    }


def save_reports(folder, report):
    report["summary"] = summarize(report["results"])

    (folder / "results.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    summary = report["summary"]
    lines = [
        "# RELAY Knowledge Development Evaluation",
        "",
        f"- Run: {report['run_id']}",
        f"- State: {report['run_state']}",
        f"- Selected cases: {report['selected_case_count']}",
        f"- Attempted cases: {summary['attempted_cases']}",
        f"- Error cases: {summary['error_cases']}",
        f"- Answer model: {report['answer_model']}",
        f"- Embedding model: {report['embedding_model']}",
        "",
        "## Automated measurements",
        "",
        "| Measurement | Result |",
        "|---|---|",
    ]

    for name, measurement in summary.items():
        if isinstance(measurement, dict):
            if measurement["rate"] is None:
                display = "Not applicable"
            else:
                percentage = measurement["rate"] * 100
                display = (
                    f"{measurement['passed']}/{measurement['total']} "
                    f"({percentage:.1f}%)"
                )

            lines.append(f"| {name} | {display} |")

    lines.extend(
        [
            "",
            "## Timing",
            "",
            f"- Median successful case: "
            f"{summary['median_successful_case_seconds']} seconds",
            f"- Slowest successful case: "
            f"{summary['slowest_successful_case_seconds']} seconds",
            "",
            "A case includes an unscoped retrieval measurement and a "
            "separate organization-scoped answer workflow.",
            "",
            "## Case results",
            "",
            "| Case | Expected | Actual | Expected evidence rank | Error |",
            "|---|---|---|---|---|",
        ]
    )

    for item in report["results"]:
        error = item.get("error") or {}
        lines.append(
            f"| {item['id']} | {item['expected_status']} | "
            f"{item.get('actual_status', 'not completed')} | "
            f"{item.get('evidence_rank') or 'not found / not applicable'} | "
            f"{error.get('type', '')} |"
        )

    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "- This is a development evaluation on curated summaries, "
            "not an independent benchmark.",
            "- Retrieval uses all active public sources without an "
            "organization filter.",
            "- Answer generation uses the selected organization's source.",
            "- Expected-status agreement is not factual accuracy.",
            "- Citation checks verify provenance and quote presence, "
            "not whether a quote fully supports a claim.",
            "- Full questions, expected-answer guides, outputs, corpus "
            "snapshot, and human-review fields are in results.json.",
        ]
    )

    (folder / "summary.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    dataset_bytes = DATASET.read_bytes()
    suite = EvaluationSuite.model_validate_json(
        dataset_bytes.decode("utf-8-sig")
    )

    if args.limit is not None and not 1 <= args.limit <= len(suite.cases):
        parser.error("--limit must be between 1 and the dataset size.")

    engine = get_engine()
    corpus = capture_corpus(engine)
    validate_suite(suite, corpus)

    selected = suite.cases[:args.limit] if args.limit else suite.cases
    supported_count = sum(
        case.expected_status == "answered" for case in suite.cases
    )

    print("Dataset cases:", len(suite.cases))
    print("Supported cases:", supported_count)
    print("Unsupported cases:", len(suite.cases) - supported_count)
    print("Active public passages:", len(corpus))
    print("Selected cases:", len(selected))

    if not args.run:
        print("Validation passed. No OpenAI calls were made.")
        print("Use --run to execute the evaluation.")
        return

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = PROJECT_ROOT / "docs/evaluation" / run_id
    folder.mkdir(parents=True, exist_ok=False)

    report = {
        "run_id": run_id,
        "run_state": "running",
        "suite_version": suite.suite_version,
        "source_version": suite.source_version,
        "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "answer_model": ANSWER_MODEL,
        "embedding_model": EMBEDDING_MODEL,
        "selected_case_count": len(selected),
        "selected_case_ids": [case.id for case in selected],
        "corpus_snapshot": list(corpus.values()),
        "results": [],
    }

    save_reports(folder, report)
    consecutive_errors = 0

    for index, case in enumerate(selected, start=1):
        print(f"[{index}/{len(selected)}] Running {case.id}...", flush=True)

        row = case.model_dump()
        row["human_review"] = {
            "answers_question": None,
            "claims_supported_by_sources": None,
            "organization_scope_correct": None,
            "abstention_appropriate": None,
            "notes": "",
        }
        row["error"] = None

        started = time.perf_counter()
        stage = "retrieval"
        stop = False

        try:
            retrieval_started = time.perf_counter()

            retrieved = search_knowledge(
                KnowledgeSearchRequest(
                    query=case.question,
                    top_k=3,
                    include_synthetic=False,
                    source_key=None,
                ),
                engine,
            )

            row["retrieval_seconds"] = round(
                time.perf_counter() - retrieval_started, 3
            )
            row["retrieval_result"] = retrieved

            source_ranks = []
            evidence_ranks = []

            for rank, match in enumerate(retrieved["matches"], start=1):
                correct_source = (
                    match["source_key"] == case.source_key
                    and match["source_version"] == suite.source_version
                )

                if correct_source:
                    source_ranks.append(rank)

                    if (
                        case.expected_evidence
                        and normalize(case.expected_evidence)
                        in normalize(match["content_text"])
                    ):
                        evidence_ranks.append(rank)

            source_rank = min(source_ranks) if source_ranks else None
            evidence_rank = min(evidence_ranks) if evidence_ranks else None

            row["source_rank"] = source_rank
            row["evidence_rank"] = evidence_rank
            row["source_hit_at_1"] = source_rank == 1
            row["source_hit_at_3"] = (
                source_rank is not None and source_rank <= 3
            )
            row["evidence_hit_at_1"] = evidence_rank == 1
            row["evidence_hit_at_3"] = (
                evidence_rank is not None and evidence_rank <= 3
            )

            stage = "answer"
            answer_started = time.perf_counter()

            answer = answer_question(
                KnowledgeSearchRequest(
                    query=case.question,
                    top_k=3,
                    include_synthetic=False,
                    source_key=case.source_key,
                ),
                engine,
            )

            row["answer_seconds"] = round(
                time.perf_counter() - answer_started, 3
            )
            row["answer_result"] = answer
            row["actual_status"] = answer["status"]
            row["status_matches_expected"] = (
                answer["status"] == case.expected_status
            )
            row["citation_integrity_passed"] = citation_integrity(
                answer, corpus
            )

            if answer["status"] == "answered":
                sources = answer.get("sources") or []
                row["source_scope_passed"] = bool(sources) and all(
                    source["source_key"] == case.source_key
                    and source["source_version"] == suite.source_version
                    and source["is_synthetic"] is False
                    for source in sources
                )
            else:
                row["source_scope_passed"] = None

            consecutive_errors = 0

        except KeyboardInterrupt:
            row["error"] = {
                "stage": stage,
                "type": "KeyboardInterrupt",
            }
            report["run_state"] = "stopped_by_user"
            stop = True

        except Exception as error:
            status_code = getattr(error, "status_code", None)

            row["error"] = {
                "stage": stage,
                "type": type(error).__name__,
                "http_status": status_code,
            }

            consecutive_errors += 1

            if status_code in {401, 403, 429} or consecutive_errors >= 3:
                report["run_state"] = "stopped_after_errors"
                stop = True

        row["total_seconds"] = round(
            time.perf_counter() - started, 3
        )
        report["results"].append(row)
        save_reports(folder, report)

        outcome = (
            row["error"]["type"]
            if row["error"]
            else row["actual_status"]
        )
        print(
            f"  {case.id}: {outcome} "
            f"({row['total_seconds']} seconds)",
            flush=True,
        )

        if stop:
            break

    if report["run_state"] == "running":
        report["run_state"] = "completed"

    save_reports(folder, report)

    print()
    print(json.dumps(report["summary"], indent=2))
    print()
    print("JSON results:", folder / "results.json")
    print("Readable report:", folder / "summary.md")


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: Could not inspect the knowledge database. "
            "Check its connection and migrations."
        )
    except (ValueError, OSError) as error:
        raise SystemExit(f"FAIL: {error}")