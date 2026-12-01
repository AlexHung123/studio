# Studio

Mac Knowledge Studio job service. Binds `127.0.0.1:8788` by default.

```bash
uvicorn studio.app:app --host 127.0.0.1 --port 8788
```

Debug-only: `STUDIO_BIND=0.0.0.0`. Data dir `$STUDIO_DATA` defaults to `~/studio-data/`.
