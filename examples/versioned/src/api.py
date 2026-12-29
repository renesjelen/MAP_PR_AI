from aiohttp import web


class Catalog:
    def routes(self):
        return [web.get('/items', self.list_items)]

    async def list_items(self, request):
        return web.json_response(['one', 'two'])
