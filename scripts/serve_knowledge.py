"""Serve the built management UI and API on the same loopback origin."""
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from rag_api.main import create_app

dist = Path(__file__).resolve().parents[1] / 'apps/web/dist'
app = create_app()
app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='web-assets')


@app.get('/', include_in_schema=False, openapi_extra={'x-access': 'public'})
def management_entry():
    return FileResponse(dist / 'index.html', headers={'Cache-Control': 'no-cache'})
