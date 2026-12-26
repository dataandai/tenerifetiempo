import type { Live } from "./live";
import { timeText } from "./format";

/** Why the page may not show the present. Nothing if all is well. */
export function Notice({ live }: { live: Live<{ as_of: string }> }) {
  if (live.data === null)
    return (
      <p className="notice" role="status">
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

export function Source() {
  return (
    <p className="source">
      Forrás: Cabildo de Tenerife, <span lang="es">datos.tenerife.es</span>, CC BY. A nyers értéket
      a szolgáltató még nem ellenőrizte. Az idő kanári idő.
    </p>
  );
}
