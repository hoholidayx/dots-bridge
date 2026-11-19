from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route


def create_app(directory):
    async def health(request):
        return JSONResponse({"status": "ok"})

    return Starlette(routes=[Route("/health", health)])
