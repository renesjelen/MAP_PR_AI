import asyncio
import json

from api import Catalog


def test_items():
    assert json.loads(asyncio.run(Catalog().list_items(None)).text) == ['one', 'two']
