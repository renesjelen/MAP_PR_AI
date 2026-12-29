from fastapi import APIRouter
from .models import Item
router = APIRouter()

@router.get("/items/{id}")
def page(id, db):
    return db.get(Item, id)
