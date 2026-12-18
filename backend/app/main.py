from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.csrf import csrf_protect
from app.core.deps import DbSession
from app.core.errors import register_error_handlers
from app.modules.budget.router import router as budget_router
from app.modules.classification.router import router as category_router
from app.modules.financial_core.router import router as transaction_router
from app.modules.identity.router import router as auth_router
from app.modules.operations.router import router as audit_router
from app.modules.wallet.router import router as wallet_router

# Dependency global: semua route, termasuk modul yang dibuat nanti,
# otomatis dilindungi CSRF tanpa perlu diingat satu per satu.
app = FastAPI(
    title="Fintrace API",
    version="0.1.0",
    dependencies=[Depends(csrf_protect)],
)
register_error_handlers(app)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(budget_router, prefix="/api/v1")
app.include_router(category_router, prefix="/api/v1")
app.include_router(wallet_router, prefix="/api/v1")
app.include_router(transaction_router, prefix="/api/v1")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness: aplikasi hidup."""
    return {"status": "ok", "env": settings.app_env}


@app.get("/health/ready")
def ready(db: DbSession) -> dict[str, str]:
    """Readiness: aplikasi siap, termasuk koneksi database."""
    try:
        db.execute(text("select 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503, detail="database unavailable"
        ) from exc
    return {"status": "ready", "database": "ok"}