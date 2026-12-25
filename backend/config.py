"""Central configuration and dataset constants."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATASET_DIR = BASE_DIR / "twiggy_genie_v1_dataset"
FRONTEND_DIR = BASE_DIR / "frontend"

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'twiggy.db').as_posix()}")
AUTO_SEED = os.getenv("AUTO_SEED", "true").lower() in ("1", "true", "yes")

# Guardrail & commerce rules
CONFIRMATION_TTL_SECONDS = int(os.getenv("CONFIRMATION_TTL_SECONDS", "600"))
HIGH_VALUE_THRESHOLD = 2000
MAX_ITEM_QUANTITY = 50
AVERAGE_COURIER_SPEED_KMH = 22.0
HANDOFF_BUFFER_MINUTES = 4

# Canonical profile & dataset values
VALID_DIETS = ("veg", "jain", "eggetarian", "nonveg")
KNOWN_ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

# Default city centers inside the dataset's lat/lng bounds
CITY_DEFAULT_COORDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
}

# Order lifecycle simulator timing (seconds since order.created_at)
ORDER_LIFECYCLE_SECONDS: list[tuple[int, str]] = [
    (0, "PLACED"),
    (30, "ACCEPTED"),
    (60, "PREPARING"),
    (120, "OUT_FOR_DELIVERY"),
    (180, "DELIVERED"),
]

CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED", "PREPARING"}

# Public demo account credentials (documented in README for quick testing)
DEMO_USER_EMAIL = os.getenv("DEMO_USER_EMAIL", "demo@twiggy.app")
DEMO_USER_PASSWORD = os.getenv("DEMO_USER_PASSWORD", "DemoUser123!")

# LLM configuration (Phase 6 Genie Agent & Phase 7 Evals)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
LLM_API_KEY = (
    os.getenv("LLM_API_KEY")
    or os.getenv("GEMINI_API_KEY")
    or os.getenv("GROQ_API_KEY")
    or os.getenv("OPENROUTER_API_KEY")
    or ""
).strip()
LLM_BASE_URL = (os.getenv("LLM_BASE_URL") or os.getenv("AI_BASE_URL") or "").strip()
LLM_MODEL = (os.getenv("LLM_MODEL") or os.getenv("AI_MODEL") or "").strip()
LLM_FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "").strip()
LLM_MAX_TOOL_STEPS = int(os.getenv("LLM_MAX_TOOL_STEPS", "8"))

PROVIDER_DEFAULTS: dict[str, tuple[str, str]] = {
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-3.5-flash-lite",
    ),
    "groq": (
        "https://api.groq.com/openai/v1",
        "llama-3.3-70b-versatile",
    ),
    "openrouter": (
        "https://openrouter.ai/api/v1",
        "google/gemini-3.5-flash-lite",
    ),
}

# Approximate per-1M-token USD paid-tier pricing for honest M6 eval cost estimates
# (Google AI Studio free tier is $0/token subject to RPM/RPD limits)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemini-2.5-flash": (0.30, 2.50),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}

