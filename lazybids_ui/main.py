# Standard library imports
import shutil
from pathlib import Path

# Third-party imports
import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from py7zr import unpack_7zarchive
from scalar_fastapi import get_scalar_api_reference
from sqlmodel import Session, select

# Local imports
from lazybids_ui.src import access, html_api, identity, models, overview, rest_api, workspace

# Try to register 7zip unpacking format, ignore if already registered
try:
    shutil.register_unpack_format("7zip", [".7z"], unpack_7zarchive)
except shutil.RegistryError:
    pass  # Format is already registered, so we can ignore this error

# Load environment variables
load_dotenv()

tags_metadata = [
    {
        "name": "RESTAPI",
        "description": "API to interact with the datasets.",
        "externalDocs": {
            "description": "LazyBIDS external docs",
            "url": "https://github.com/roelant001/lazybids",
        },
    },
    {
        "name": "HTML",
        "description": "'API' to interact with the web interface, using HTML and HTMX.",
        "externalDocs": {
            "description": "HTML external docs",
            "url": "https://htmx.org/",
        },
    },
]

app = FastAPI(openapi_tags=tags_metadata)

app.include_router(rest_api.router)
app.include_router(html_api.router)

static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

identity.configure(app)
app.include_router(workspace.router)
app.include_router(overview.router)


@app.middleware("http")
async def browser_boundary(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        expected = getattr(app.state, "origin", str(request.base_url).rstrip("/"))
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Cross-site request rejected"}, 403)
        if origin and origin != expected:
            return JSONResponse({"detail": "Cross-origin request rejected"}, 403)
        if app.state.issuer and not origin and "authorization" not in request.headers:
            return JSONResponse({"detail": "Missing Origin"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = (
        "same-origin" if request.url.path == "/admin" else "no-referrer"
    )
    response.headers["X-Frame-Options"] = "DENY"
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    if response.status_code == 401 and app.state.issuer and request.url.path in ("/", "/admin"):
        return RedirectResponse("/login")
    return response


@app.get("/scalar", include_in_schema=False)
async def scalar_html():
    return get_scalar_api_reference(
        openapi_url=app.openapi_url,
        title=app.title,
    )


# Add a new endpoint to check job status
@app.get("/job_status/{job_id}", tags=["HTML"])
async def check_job_status(job_id: str, db: Session = Depends(models.get_db)):
    item = db.exec(select(models.Dataset).where(models.Dataset.taskID == job_id)).first()
    if not item or not access.allowed(db, item.project_id, "viewer"):
        return {"job_id": job_id, "status": "Not found"}
    return {"job_id": job_id, "status": item.state}


@app.get("/", response_class=HTMLResponse, tags=["HTML"])
@app.get("/index/{url}", response_class=HTMLResponse, tags=["HTML"])
@app.get("/index/{url}/{url2}", response_class=HTMLResponse, tags=["HTML"])
async def root(request: Request, url: str = "", url2: str = "", user=Depends(identity.identify)):
    if not url:
        context = {"mainViewURL": "/html/datasets"}
    elif not url2:
        context = {"mainViewURL": f"/html/{url}"}
    else:
        context = {"mainViewURL": f"/html/{url}/{url2}"}
    context["request"] = request
    context["shared"] = not user.local
    return templates.TemplateResponse(request, "root.html", context)


def run():
    uvicorn.run(
        "lazybids_ui.main:app", host="127.0.0.1", port=8000, access_log=False, proxy_headers=False
    )
