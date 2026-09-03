from fastapi import APIRouter, Request, Form, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path

from app.config import settings
from app.web.auth import create_access_token, COOKIE_NAME, get_current_admin

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if await get_current_admin(request):
        return RedirectResponse("/admin/dashboard", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(request=request, name="login.html", context={"error": None})

@router.post("/login", response_class=HTMLResponse)
async def process_login(
    request: Request,
    response: Response,
    username: str = Form(...),
    password: str = Form(...)
):
    if username == settings.WEB_ADMIN_USERNAME and password == settings.WEB_ADMIN_PASSWORD:
        token = create_access_token({"sub": username})
        resp = RedirectResponse("/admin/dashboard", status_code=status.HTTP_302_FOUND)
        resp.set_cookie(
            key=COOKIE_NAME,
            value=token,
            httponly=True,
            max_age=7 * 24 * 3600,
            samesite="lax"
        )
        return resp
    
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": "نام کاربری یا رمز عبور اشتباه است!"},
        status_code=400
    )

@router.get("/logout")
async def process_logout():
    resp = RedirectResponse("/admin/login", status_code=status.HTTP_302_FOUND)
    resp.delete_cookie(COOKIE_NAME)
    return resp
