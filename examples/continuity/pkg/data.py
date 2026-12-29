from fastapi import APIRouter, HTTPException
from pkg.access import allowed

router = APIRouter()

@router.get("/books/{book_id}", response_model=dict)
def book_data(book_id: int):
    return {"id": book_id}

@router.delete("/books/{book_id}", status_code=204)
def remove_book(book_id: int):
    if not allowed(book_id):
        raise HTTPException(status_code=403)
    return None
