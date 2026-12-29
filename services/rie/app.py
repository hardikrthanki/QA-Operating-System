from fastapi import FastAPI

app = FastAPI(title="PIOS RIE", version="0.2.0")


@app.get("/health")
def health():
    return {"status": "reserved", "service": "rie", "stage": 4}
