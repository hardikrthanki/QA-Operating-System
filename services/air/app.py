from fastapi import FastAPI

app = FastAPI(title="PIOS AIR", version="0.2.0")


@app.get("/health")
def health():
    return {"status": "reserved", "service": "air", "stage": 5}
