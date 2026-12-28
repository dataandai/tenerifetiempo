import type { Station } from "./api";
import type { Live } from "./live";
import { networksOf } from "./networks";
import { timeText } from "./format";

/** Why the page may not show the present. Nothing if all is well. */
export function Notice({ live }: { live: Live<{ as_of: string }> }) {
  if (live.data === null)
    return (
      <p className={live.failed ? "notice error" : "notice"} role="status">
        {live.failed ? "Nem érhető el a mérési szolgáltatás. Nincs korábbi mentett adat." : "Betöltés…"}
      </p>
    );
  if (live.now === null)
    return (
      <p className="notice" role="status">
        A készülék órája megváltozott, a mérések kora nem ismert. Friss adatra várunk.
      </p>
    );
  if (!live.failed) return null;
  return (
    <p className="notice" role="status">
      Nincs kapcsolat. Utolsó frissítés: {timeText(Date.parse(live.data.as_of), live.now)}. Az
      állomások állapota is akkori.
    </p>
  );
}

/** The sources of what this page shows. */
export function Source({ stations }: { stations: Station[] }) {
  return (
    <p className="source">
      Forrás:{" "}
      {networksOf(stations).map(({ source, site, terms }, n) => (
        <span key={site}>
          {n > 0 && "; "}
          {source}, <span lang="es">{site}</span>, {terms}
        </span>
      ))}
      . A nyers értéket a szolgáltató még nem ellenőrizte. Az idő kanári idő.
    </p>
  );
}
