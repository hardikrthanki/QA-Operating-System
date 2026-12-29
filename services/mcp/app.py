from fastapi import FastAPI

app = FastAPI(title="PIOS MCP", version="0.2.0")


@app.get("/health")
def health():
    return {"status": "reserved", "service": "mcp", "stage": 3}
