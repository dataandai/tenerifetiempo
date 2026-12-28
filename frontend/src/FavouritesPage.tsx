import { type Snapshot, snapshotUrl } from "./api";
import { toggle, useFavourites } from "./favourites";
import { useWords } from "./language";
import { LatestLine } from "./Line";
import { useLive } from "./live";
import { Notice, Source } from "./Notice";
import { Clock, Page, Picture } from "./Page";
import { sceneOf } from "./scene";

/** The chosen stations, in the order of choosing. Nothing is asked for an empty list. */
export function FavouritesPage() {
  const { ids, kept } = useFavourites();
  return ids.length > 0 ? <Chosen ids={ids} kept={kept} /> : <Empty />;
}

function Title() {
  const { t } = useWords();
  return (
    <header className="title">
      <div className="meta">
        <Clock />
      </div>
      <h1>{t.favourites}</h1>
      <p>{t.temperature}</p>
    </header>
  );
}

function Empty() {
  const { t } = useWords();
  return (
    <Page visual={<Picture scene={sceneOf(null)} />}>
      <Title />
      <p className="hint">{t.noFavourites}</p>
    </Page>
  );
}

function Chosen({ ids, kept }: { ids: string[]; kept: boolean }) {
  const { t } = useWords();
  const live = useLive<Snapshot>(snapshotUrl);
  const all = new Map(live.data?.stations.map((row) => [row.station.station, row]));
  const found = ids.flatMap((id) => all.get(id) ?? []);
  return (
    <Page visual={<Picture scene={sceneOf(live.now)} />}>
      <Title />
      <Notice live={live} />
      {!kept && <p className="notice">{t.favouritesNotKept}</p>}
      {live.data && (
        <ul className="lines">
          {ids.map((id) => {
            const row = all.get(id);
            return (
              <li key={id}>
                {row ? (
                  <LatestLine {...row} now={live.now} />
                ) : (
                  <div className="line">
                    <span className="where">
                      <span className="name">{id}</span>
                      <span className="small">{t.stationGone}</span>
                    </span>
                    <button type="button" className="pill" aria-label={`${t.remove}: ${id}`} onClick={() => toggle(id)}>
                      {t.remove}
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {found.length > 0 && <Source stations={found.map((row) => row.station)} />}
    </Page>
  );
}
