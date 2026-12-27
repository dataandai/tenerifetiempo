"""The recipe and the rules of the evaluation. Every run keeps its own full copy.

The limits are engineering starting points, not proven meteorological thresholds.
"""

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

REGIONS = {
    "nordeste": ["Santa Cruz de Tenerife", "San Cristóbal de La Laguna", "Tegueste", "El Rosario"],
    "acentejo": [
        "Tacoronte",
        "El Sauzal",
        "La Matanza de Acentejo",
        "La Victoria de Acentejo",
        "Santa Úrsula",
    ],
    "orotava": ["La Orotava", "Los Realejos", "Puerto de la Cruz"],
    "icod-daute": [
        "San Juan de la Rambla",
        "La Guancha",
        "Icod de los Vinos",
        "Garachico",
        "El Tanque",
        "Los Silos",
        "Buenavista del Norte",
    ],
    "oeste": ["Santiago del Teide", "Guía de Isora", "Adeje"],
    "sur": ["Arona", "Vilaflor", "San Miguel de Abona", "Granadilla de Abona"],
    "sureste": ["Arico", "Fasnia", "Güímar", "Arafo", "Candelaria"],
}
SIDES = {
    "nordeste": "northeast",
    "acentejo": "north",
    "orotava": "north",
    "icod-daute": "north",
    "oeste": "south",
    "sur": "south",
    "sureste": "south",
}


@dataclass(frozen=True)
class Config:
    recipe_version: str = "m6.1-v1"
    crs: str = "EPSG:32628"
    accepted_states: list[str] = field(default_factory=lambda: ["validated"])
    same_site_m: float = 100.0
    idw_power: float = 2.0
    residual_power: float = 2.0
    min_sites_idw: int = 3
    min_sites_trend: int = 8
    max_condition: float = 100.0  # of the centred and scaled design matrix
    # Choosing the powers. Uses only times before ``test_from``.
    tuning_powers: list[float] = field(default_factory=lambda: [2.0, 1.0, 3.0])
    min_days_tuning: int = 10
    test_from: str | None = None  # times from here on stay closed until --open-test
    # Uncertainty of the difference between two models.
    block_days: int = 3
    min_days_bootstrap: int = 10
    bootstrap_samples: int = 2000
    seed: int = 20261227
    regions: dict[str, list[str]] = field(default_factory=lambda: dict(REGIONS))
    sides: dict[str, str] = field(default_factory=lambda: dict(SIDES))

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def with_changes(self, **changes: Any) -> "Config":
        return replace(self, **changes)


def load(path: Path | None) -> Config:
    """The file only names what differs. An unknown name is an error."""
    return Config(**json.loads(path.read_text("utf-8"))) if path else Config()
