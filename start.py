import os
from pathlib import Path

data = Path(os.getenv("DATA_DIR", "/app/data"))
fresh = not (data / "goodworks.db").exists()
if fresh:
    password = os.getenv("ADMIN_PASSWORD", "")
    if len(password) < 12 or password == "ganti-min-12-karakter":
        raise RuntimeError("Isi ADMIN_PASSWORD minimal 12 karakter sebelum deploy.")
    import seed
    seed.run()

os.execvp("gunicorn", ["gunicorn", "--workers", "1", "--bind", "0.0.0.0:8000", "--access-logfile", "-", "app:app"])
