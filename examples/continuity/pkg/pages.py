from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

@router.get("/books/{book_id}", response_class=HTMLResponse)
def book_page(book_id: int):
    return "<p>Example</p>"
