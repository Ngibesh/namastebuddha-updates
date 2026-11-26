import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("NAMASTE_BUDDHA_DATA_DIR", BASE)
os.chdir(BASE)
sys.path.insert(0, BASE)

import uvicorn

uvicorn.run("server:app", host="0.0.0.0", port=8787, timeout_graceful_shutdown=1)
