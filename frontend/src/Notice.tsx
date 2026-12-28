import type { Station } from "./api";
import { useWords } from "./language";
import type { Live } from "./live";
import { networksOf, siteOf } from "./networks";

/** Why the page may not show the present. Nothing if all is well. */
export function Notice({ live }: { live: Live<{ as_of: string }> }) {
  const { t, f } = useWords();
  if (live.data === null)
    return (
      <p className={live.failed ? "notice error" : "notice"} role="status">
        {live.failed ? t.noService : t.loading}
      </p>
    );
  if (live.now !== null && !live.failed) return null;
  return (
    <p className="notice" role="status">
      {live.now === null ? t.clockChanged : t.offline(f.time(Date.parse(live.data.as_of), live.now))}
    </p>
  );
}

/** The sources of what this page shows. */
export function Source({ stations }: { stations: Station[] }) {
  const { t } = useWords();
  return (
    <p className="source">
      {t.source}:{" "}
      {networksOf(stations).map((network, n) => (
        <span key={network}>
          {n > 0 && "; "}
          {t.networks[network].source}, <span lang="es">{siteOf(network)}</span>,{" "}
          {t.networks[network].terms}
        </span>
      ))}
      . {t.sourceNote}
    </p>
  );
}
