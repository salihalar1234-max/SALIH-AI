from salih_ai.config import settings
import uvicorn

if __name__ == "__main__":
    uvicorn.run("salih_ai.main:app", host=settings.host, port=settings.port, reload=False)
