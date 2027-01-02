"""
Cloud Run Scheme Processor Service.

Full pipeline for processing new scheme submissions:
1. Scrape URL with crawl4ai + Playwright
2. Research the scheme with a LangGraph agent (fallback: one Azure OpenAI extraction call)
3. Extract contacts with regex (fallback only)
4. Get planning area from OneMap API
5. Update Firestore with results
   (the hourly Cloud Function then adds a row to the Notion review board)
"""

import os

from app.content_check import REVIEW_MODEL
from app.models import ProcessRequest, ProcessResponse
from app.pipeline import process_scheme
from fastapi import FastAPI, HTTPException
from loguru import logger
from pydantic import BaseModel


app = FastAPI(
    title="Scheme Processor", description="Cloud Run service for processing new scheme submissions", version="0.1.0"
)


class HealthResponse(BaseModel):
    """Response body for /health endpoint."""

    status: str


@app.get("/health", response_model=HealthResponse)
async def health():
    """Health check endpoint."""
    return HealthResponse(status="healthy")


@app.get("/health/model", response_model=HealthResponse)
def model_health():
    """Ask the service's model and the content check's model for a few tokens. deploy.sh calls this on a new
    revision before it takes traffic, so a retired deployment name fails the deploy instead of every research run."""
    from openai import AzureOpenAI

    for deployment in sorted({os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-6-luna"), REVIEW_MODEL}):
        try:
            with AzureOpenAI(
                api_key=os.getenv("AZURE_OPENAI_API_KEY_SEA", ""),
                azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT_SEA", ""),
                api_version=os.getenv("OPENAI_API_VERSION", "2025-01-01-preview"),
                timeout=60,
            ) as client:
                client.chat.completions.create(
                    model=deployment, messages=[{"role": "user", "content": "Say OK."}], max_completion_tokens=16
                )
        except Exception as e:
            logger.error(f"Model check failed for {deployment}: {e}")
            raise HTTPException(status_code=503, detail=f"{deployment}: {type(e).__name__}")
    return HealthResponse(status="healthy")


@app.post("/process", response_model=ProcessResponse)
async def process(request: ProcessRequest):
    """
    Process a new scheme submission.

    Runs the full pipeline:
    1. Scrape URL
    2. Extract fields with LLM
    3. Extract contacts with regex
    4. Get planning area
    5. Update Firestore, ready for review
    """
    logger.info(f"Processing scheme: {request.doc_id} - {request.scheme_name}")

    try:
        result = await process_scheme(
            doc_id=request.doc_id,
            scheme_name=request.scheme_name,
            scheme_url=request.scheme_url,
            original_data=request.original_data,
            type_of_request=request.type_of_request,
            target_scheme_id=request.target_scheme_id,
        )
        return ProcessResponse(**result)

    except Exception as e:
        logger.error(f"Processing failed for {request.doc_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8081))
    uvicorn.run(app, host="0.0.0.0", port=port)
