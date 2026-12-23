"""Authenticated REST routes for the standalone toolbox."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from fastapi.routing import APIRoute

from app import deps

from . import schemas
from .service import Toolbox, ToolboxError


class ToolboxRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def with_toolbox_errors(request):
            try:
                return await handle(request)
            except ToolboxError as exc:
                raise deps.api_error(exc.status, exc.code, str(exc)) from exc

        return with_toolbox_errors


def get_toolbox(user=Depends(deps.require_password_changed), conn=Depends(deps.get_db)):
    return Toolbox(conn, user["id"])


router = APIRouter(prefix="/toolbox", tags=["toolbox"], route_class=ToolboxRoute)
Service = Annotated[Toolbox, Depends(get_toolbox)]
PathID = Annotated[str, Path(min_length=1, max_length=160)]


@router.post("/search/videos")
def search_videos(body: schemas.VideoSearch, service: Service):
    return service.search(body)


@router.post("/search/products")
def search_products(body: schemas.ProductSearch, service: Service):
    return service.search(body)


@router.post("/authors/search")
def search_authors(body: schemas.AuthorSearch, service: Service):
    return service.search_authors(body)


@router.get("/author/{author_id}/products")
def author_products(author_id: PathID, service: Service, query: Annotated[schemas.AuthorActivity, Query()]):
    return service.author_activity(author_id, query, "products")


@router.get("/author/{author_id}/videos")
def author_videos(author_id: PathID, service: Service, query: Annotated[schemas.AuthorActivity, Query()]):
    return service.author_activity(author_id, query, "videos")


@router.post("/video/storyboard")
def storyboard(body: schemas.StoryboardInput, service: Service):
    return service.storyboard(body)


@router.post("/video/understanding")
def submit_understanding(body: schemas.UnderstandingInput, service: Service):
    return service.submit_understanding(body)


@router.get("/video/understanding/{task_id}")
def poll_understanding(task_id: PathID, service: Service):
    return service.poll_understanding(task_id)


@router.get("/product/{product_id}/videos")
def product_videos(product_id: PathID, service: Service):
    return service.product_videos(product_id)


@router.get("/product/{product_id}/detail")
def product_detail(product_id: PathID, service: Service):
    return service.product_detail(product_id)


@router.post("/video/rewrite")
async def rewrite(body: schemas.RewriteInput, service: Service):
    return await service.rewrite(body)


@router.post("/authors/analyze")
async def analyze_author(body: schemas.AuthorAnalyzeInput, service: Service):
    return await service.analyze_author(body)
