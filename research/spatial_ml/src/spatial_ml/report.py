"""The run in words and tables, for a reader (Hungarian)."""

from collections.abc import Mapping
from typing import Any

from .config import Config

NAMES = {
    "nearest": "Legközelebbi állomás",
    "idw": "IDW",
    "trend_idw": "Lineáris trend + IDW a maradékokra",
}
SCHEMES = {
    "site_out": "Egy hely elrejtve",
    "region_out": "Egy egész tájegység elrejtve",
}


def _n(value: float | None, digits: int = 2) -> str:
    return "–" if value is None else f"{value:.{digits}f}".replace(".", ",")


def _reasons(found: Mapping[str, int]) -> str:
    return ", ".join(f"`{k}` {v}" for k, v in found.items()) or "–"


def _table(found: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Modell | Becslés / célpont | Lefedettség | Hely | MAE °C | RMSE °C | Átlaghiba °C"
        " | P95 °C | Nincs becslés |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for model, m in found.items():
        share = None if m["coverage"] is None else 100 * m["coverage"]
        lines.append(
            f"| {NAMES[model]} | {m['estimates']} / {m['targets']} | {_n(share, 1)}% | {m['sites']}"
            f" | {_n(m['mae'])} | {_n(m['rmse'])} | {_n(m['bias'])} | {_n(m['p95_abs'])}"
            f" | {_reasons(m['no_estimate'])} |"
        )
    return lines


def _period(title: str, found: Mapping[str, Any]) -> list[str]:
    lines = [f"## {title}", ""]
    for scheme, m in found.items():
        lines += [f"### {SCHEMES[scheme]}", "", "Minden modell a saját lefedettségén:", ""]
        lines += [*_table(m["own_coverage"]), ""]
        if not m["common_points"]:
            lines += ["Nincs olyan pont, amelyre minden modell adott becslést.", ""]
            continue
        lines += ["Csak a közös pontokon:", "", *_table(m["common_points"]), ""]
        lines += [
            "| Párosított különbség (abszolút hiba) | Pár | Nap | °C | 95%-os tartomány |",
            "|---|---|---|---|---|",
        ]
        for name, d in m["paired"].items():
            interval = d["interval_95"]
            shown = " … ".join(map(_n, interval)) if interval else "elégtelen bizonyíték"
            lines.append(
                f"| `{name}` | {d['pairs']} | {d['days']}"
                f" | {_n(d['mean_abs_error_difference'])} | {shown} |"
            )
        lines += ["", "Bontás, MAE °C (közös pontok):", ""]
        lines += [
            "| Szempont | Csoport | Pont | " + " | ".join(NAMES.values()) + " |",
            "|---|---|---|" + "---|" * len(NAMES),
        ]
        for aspect, groups in m["common_points_by"].items():
            if aspect == "site":
                continue
            for label, models in groups.items():
                cells = " | ".join(_n(models[name]["mae"]) for name in NAMES)
                lines.append(
                    f"| {aspect} | {label} | {models['trend_idw']['estimates']} | {cells} |"
                )
        worst = sorted(
            m["common_points_by"]["site"].items(), key=lambda s: -s[1]["trend_idw"]["mae"]
        )[:5]
        lines += ["", "A trendmodell öt legrosszabb helye (MAE / átlaghiba °C): "]
        lines += [
            ", ".join(
                f"`{s}` {_n(e['trend_idw']['mae'])} / {_n(e['trend_idw']['bias'])}"
                for s, e in worst
            ),
            "",
        ]
    return lines


def write(manifest: Mapping[str, Any], recipe: Config, summary: Mapping[str, Any]) -> str:
    source = manifest["input"]
    synthetic = source["origin"] == "synthetic"
    lines = [f"# Futás · {manifest['run_id']}", ""]
    if synthetic:
        lines += [
            "**SZINTETIKUS TESZTADAT. A számok csak a program helyességéről szólnak, "
            "a tenerifei pontosságról semmit.**",
            "",
        ]
    lines += [
        "Becslés, nem mérés. Adott időpont térbeli becslése, nem előrejelzés.",
        "",
        "| | |",
        "|---|---|",
        f"| Bemenet | `{source['content_sha256'][:16]}`, {source['origin']} |",
        f"| Ismeret | `{source['mode']}`, döntések eddig: {source['knowledge']} |",
        f"| Elfogadott állapot | {', '.join(recipe.accepted_states)} |",
        f"| Kitevők | IDW {recipe.idw_power}, maradék {recipe.residual_power}."
        f" {summary['tuning']['result']} |",
        f"| Fejlesztési időszak | {summary['times']['development']} időpont,"
        f" {summary['days']['development']} nap |",
        f"| Lezárt teszt | {summary['times']['test']} időpont, {summary['days']['test']} nap, "
        + (
            f"megnyitva (korábban {manifest['test_opened_before']} alkalommal) |"
            if manifest["test_opened"]
            else "nincs megnyitva |"
        ),
        f"| Felhasználás | {source['source_terms']} |",
        "",
    ]
    if source["mode"] == "retrospective":
        lines += [
            "**Retrospektív eredmény.** Nem bizonyított, hogy ezek a döntések "
            "az adott időpontban már olvashatók voltak.",
            "",
        ]
    if "raw" in recipe.accepted_states:
        lines += [
            "**Nyers, a forrás által nem ellenőrzött értékeket is használ.** "
            "A hibák a műszer hibáit is tartalmazzák.",
            "",
        ]
    if recipe.min_days_bootstrap > summary["days"]["development"]:
        lines += [
            f"**Elégtelen bizonyíték:** {summary['days']['development']} nap, a modellek "
            f"összevetéséhez legalább {recipe.min_days_bootstrap} kell.",
            "",
        ]
    first, second = summary["excluded"]["development"], summary["excluded"]["test"]
    lines += [
        "## Kizárt bemeneti sorok",
        "",
        f"Fejlesztési időszak: {summary['rows']['development']} sor. "
        f"Lezárt időszak: {summary['rows']['test']} sor.",
        "",
        "| Ok | Fejlesztési | Lezárt |",
        "|---|---|---|",
        *(
            f"| `{reason}` | {first.get(reason, 0)} | {second.get(reason, 0)} |"
            for reason in sorted(first | second)
        ),
        "",
    ]
    lines += _period("Fejlesztési időszak", summary["development"])
    if summary["test"]:
        lines += _period("Lezárt teszt", summary["test"])
    tuning = summary["tuning"]["candidates"]
    lines += ["## Kitevők a fejlesztési időszakon, MAE °C", "", "| Modell | Kitevő | MAE |"]
    lines += ["|---|---|---|"]
    lines += [f"| {NAMES[m]} | {p} | {_n(e, 3)} |" for m, t in tuning.items() for p, e in t.items()]
    lines += [
        "",
        "## Amit ez a futás nem mond meg",
        "",
        "- Inverziót nem értékeltünk, mert nincs hozzá ellenőrizhető címke.",
        "- A hiba a műszer, a felállítás és a becslés hibájának összege.",
        "- Csak állomások helyére szól. Térképrácsra nem készült becslés.",
        "- A napok és napszakok UTC szerintiek.",
        "- A korlátok (legalább 8 hely, konvex burok) mérnöki induló értékek.",
        "",
    ]
    return "\n".join(lines)
