"""Versioned API v1 router registry."""

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.battles import router as battles_router
from app.api.v1.matches import router as matches_router
from app.api.v1.matchmaking import router as matchmaking_router
from app.api.v1.progression import router as progression_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth_router)
api_v1_router.include_router(matchmaking_router)
api_v1_router.include_router(battles_router)
api_v1_router.include_router(matches_router)
api_v1_router.include_router(progression_router)
