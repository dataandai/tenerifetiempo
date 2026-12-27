"""What each product is, and what we may do with it. What is not a clear yes is a no."""

import json
from importlib.resources import files
from typing import Any

from .store import Blocked

REGISTRY = json.loads(files(__package__).joinpath("products.json").read_text("utf-8"))
SOURCES: dict[str, dict[str, Any]] = REGISTRY["sources"]
PRODUCTS: dict[str, dict[str, Any]] = REGISTRY["products"]
RIGHTS: dict[str, dict[str, Any]] = REGISTRY["rights"]
QUESTIONS = ("automated_access", "local_retention", "ml_use", "derived_result", "public_display")


def require(name: str, *uses: str) -> None:
    rights = RIGHTS[PRODUCTS[name]["rights"]]
    refused = [use for use in uses if rights.get(use) != "yes"]
    if refused:
        raise Blocked("no clear right: " + ", ".join(refused))
