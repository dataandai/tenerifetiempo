/** Positions and distances on the island. Nothing here leaves the device. */

const RAD = Math.PI / 180;
// WGS84
const A = 6_378_137;
const E2 = 0.00669437999014;

/** Metres per radian of latitude and of longitude at this latitude. */
function radii(latitude: number): [number, number] {
  const w = 1 - E2 * Math.sin(latitude) ** 2;
  return [(A * (1 - E2)) / w ** 1.5, (A / Math.sqrt(w)) * Math.cos(latitude)];
}

export interface Place {
  lat: number;
  lon: number;
}

/** Distance along the ellipsoid. Within a metre or so anywhere on the island. */
export function metresBetween(a: Place, b: Place): number {
  const [north, east] = radii(((a.lat + b.lat) / 2) * RAD);
  return Math.hypot((a.lat - b.lat) * RAD * north, (a.lon - b.lon) * RAD * east);
}

/** "840 m", "4,2 km", "37 km" */
export function distanceText(metres: number): string {
  if (metres < 995) return `${Math.round(metres / 10) * 10} m`;
  const km = metres / 1000;
  return `${km < 9.95 ? km.toFixed(1).replace(".", ",") : Math.round(km)} km`;
}

// One flat plane for the whole map: x to the east, y to the south, in kilometres.
const CENTRE: Place = { lat: 28.29, lon: -16.52 };
const [NORTH, EAST] = radii(CENTRE.lat * RAD).map((r) => (r * RAD) / 1000) as [number, number];

export interface XY {
  x: number;
  y: number;
}
export const toPlane = ({ lat, lon }: Place): XY => ({
  x: (lon - CENTRE.lon) * EAST,
  y: (CENTRE.lat - lat) * NORTH,
});
export const toPlace = ({ x, y }: XY): Place => ({
  lat: CENTRE.lat - y / NORTH,
  lon: CENTRE.lon + x / EAST,
});

export interface Group<T> extends XY {
  members: T[];
}

/**
 * Joins the two nearest overlapping points until no two boxes of this size overlap.
 * A point left alone stays exactly where it is. A group stands in the middle of its
 * members and gets a smaller, square box.
 */
export function grouped<T extends XY>(
  points: T[],
  box: { width: number; height: number },
  square: number,
): Group<T>[] {
  const groups: Group<T>[] = points.map((p) => ({ x: p.x, y: p.y, members: [p] }));
  for (;;) {
    let best: [number, number] | null = null;
    let least = Infinity;
    for (let i = 1; i < groups.length; i++)
      for (let j = 0; j < i; j++) {
        const [a, b] = [groups[i]!, groups[j]!];
        const [dx, dy] = [a.x - b.x, a.y - b.y];
        const apart = dx * dx + dy * dy;
        if (apart < least && touch(a, b, box, square)) [best, least] = [[i, j], apart];
      }
    if (best === null) return groups;
    const [i, j] = best;
    const members = [...groups[i]!.members, ...groups[j]!.members];
    const mean = (pick: (p: T) => number) =>
      members.reduce((sum, p) => sum + pick(p), 0) / members.length;
    groups[j] = { x: mean((p) => p.x), y: mean((p) => p.y), members };
    groups.splice(i, 1);
  }
}

/** Boxes hang from the same height above their point, see ``.marker``. */
export function touch<T>(
  a: Group<T>,
  b: Group<T>,
  box: { width: number; height: number },
  square: number,
): boolean {
  const size = (g: Group<T>) =>
    g.members.length > 1 ? { width: square, height: square } : box;
  const [upper, lower] = a.y <= b.y ? [a, b] : [b, a];
  return (
    Math.abs(a.x - b.x) < (size(a).width + size(b).width) / 2 &&
    lower.y - upper.y < size(upper).height
  );
}
