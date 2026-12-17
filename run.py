"""Local runner using Waitress WSGI server (or Flask dev server when requested)."""

import os
from waitress import serve
from app import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print(f"MediStock running on http://{host}:{port} (Waitress WSGI, debug=False)")
    serve(app, host=host, port=port)
