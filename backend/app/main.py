from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from . import devices as svc
from .ai.providers import Provider, build_provider
from .config import Settings
from .db import connect, init_db
from .importer import import_if_empty
from .schemas import DeviceList, DeviceOut, DeviceUpdate, HistoryEntry

log = logging.getLogger("assetdesk")

SortField = Literal["id", "asset_tag", "serial_number", "device_type", "manufacturer", "model", "status",
                    "assigned_to", "country", "purchase_date", "warranty_end", "cost"]


def get_conn(request: Request) -> Iterator:
    conn = connect(request.app.state.settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


def create_app(settings: Settings | None = None, provider: Provider | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = connect(settings.database_path)
        init_db(conn)
        if settings.import_on_startup:
            import_if_empty(conn, settings.csv_path)
        conn.close()
        yield

    app = FastAPI(title="Asset Desk API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.provider = provider or build_provider(settings)

    @app.exception_handler(svc.NotFound)
    async def _nf(_: Request, e: svc.NotFound):
        return JSONResponse(status_code=404, content={"detail": str(e)})

    @app.exception_handler(svc.Conflict)
    async def _conflict(_: Request, e: svc.Conflict):
        return JSONResponse(status_code=409, content={"detail": str(e)})

    @app.exception_handler(svc.ValidationFailed)
    async def _invalid(_: Request, e: svc.ValidationFailed):
        return JSONResponse(status_code=422, content={"detail": str(e), "errors": e.errors})

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/devices", response_model=DeviceList)
    def list_devices(
        q: str | None = Query(None, max_length=100, description="Search tag, serial, model, user, country..."),
        country: str | None = Query(None, max_length=60),
        status: str | None = Query(None, max_length=40),
        device_type: str | None = Query(None, max_length=40),
        manufacturer: str | None = Query(None, max_length=60),
        sort: SortField = "asset_tag",
        order: Literal["asc", "desc"] = "asc",
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=200),
        conn=Depends(get_conn),
    ):
        return svc.list_devices(conn, q=q, country=country, status=status, device_type=device_type,
                                manufacturer=manufacturer, sort=sort, order=order, page=page, page_size=page_size)

    @app.get("/devices/filters")
    def filters(conn=Depends(get_conn)):
        return svc.filter_options(conn)

    @app.get("/devices/{device_id}", response_model=DeviceOut)
    def get_device(device_id: int, conn=Depends(get_conn)):
        return svc.get_device(conn, device_id)

    @app.patch("/devices/{device_id}", response_model=DeviceOut)
    def update_device(device_id: int, body: DeviceUpdate, conn=Depends(get_conn)):
        changes = body.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(status_code=422, detail="No fields supplied to update")
        return svc.apply_changes(conn, device_id, changes, source="manual")

    @app.get("/devices/{device_id}/history", response_model=list[HistoryEntry])
    def device_history(device_id: int, conn=Depends(get_conn)):
        return svc.history(conn, device_id)

    @app.get("/meta")
    def meta():
        """Canonical vocabularies, so clients never hard-code them."""
        from . import normalization as n
        return {"countries": list(n.CANONICAL_COUNTRIES), "statuses": list(n.CANONICAL_STATUSES),
                "manufacturers": list(n.CANONICAL_MANUFACTURERS), "device_types": list(n.DEVICE_TYPES),
                "ai_provider": app.state.provider.name}

    @app.get("/summary")
    def summary(conn=Depends(get_conn)):
        return svc.summary(conn)

    from .routes_quality import router as quality_router
    app.include_router(quality_router)
    return app


app = create_app()  # uvicorn app.main:app
