from fastapi import FastAPI

app = FastAPI(title="PIOS RAG", version="0.2.0")


@app.get("/health")
def health():
    return {"status": "reserved", "service": "rag", "stage": 3}
