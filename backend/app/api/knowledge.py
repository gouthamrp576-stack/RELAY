"""HTTP endpoint for retrieval-augmented knowledge answers."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    OpenAIError,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_engine
from backend.app.knowledge_answering import answer_question
from backend.app.knowledge_errors import KnowledgeConfigurationError
from backend.app.knowledge_retrieval import KnowledgeSearchRequest
from backend.app.schemas.knowledge import (
    KnowledgeAnswerResponse,
    KnowledgeErrorResponse,
)


router = APIRouter(
    prefix="/knowledge",
    tags=["Knowledge"],
)


@router.post(
    "/answer",
    operation_id="answer_knowledge",
    summary="Answer a question using retrieved source passages",
    response_model=KnowledgeAnswerResponse,
    responses={
        502: {
            "model": KnowledgeErrorResponse,
            "description": "Upstream response or answer validation failed",
        },
        503: {
            "model": KnowledgeErrorResponse,
            "description": "Knowledge service unavailable",
        },
        504: {
            "model": KnowledgeErrorResponse,
            "description": "Upstream request timed out",
        },
    },
)
def answer_knowledge(
    request: KnowledgeSearchRequest,
    engine: Annotated[Engine, Depends(get_engine)],
) -> KnowledgeAnswerResponse:
    """Return a cited answer or an explicit insufficient-evidence result."""

    try:
        result = answer_question(request, engine)
        return KnowledgeAnswerResponse.model_validate(result)

    except KnowledgeConfigurationError:
        raise HTTPException(
            status_code=503,
            detail="The knowledge service is not configured.",
        ) from None

    except APITimeoutError:
        raise HTTPException(
            status_code=504,
            detail="The knowledge service timed out. Try again later.",
        ) from None

    except APIConnectionError:
        raise HTTPException(
            status_code=503,
            detail="The knowledge service could not reach its AI provider.",
        ) from None

    except APIStatusError as error:
        if error.status_code in {401, 403, 429}:
            raise HTTPException(
                status_code=503,
                detail="The AI provider is currently unavailable to this service.",
            ) from None

        raise HTTPException(
            status_code=502,
            detail="The AI provider returned an unsuccessful response.",
        ) from None

    except OpenAIError:
        raise HTTPException(
            status_code=502,
            detail="The AI provider response could not be processed.",
        ) from None

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="The knowledge database is currently unavailable.",
        ) from None

    except ValueError:
        raise HTTPException(
            status_code=502,
            detail="The generated answer could not be validated.",
        ) from None