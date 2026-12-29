from fastapi import FastAPI

app = FastAPI(title="PIOS RI", version="0.2.0")


@app.get("/health")
def health():
    return {"status": "reserved", "service": "ri", "stage": 6}
