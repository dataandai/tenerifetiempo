/**
 * Turns one Overpass answer into src/coast.json: the outline of Tenerife.
 *
 *   curl --data-urlencode 'data=[out:json][timeout:90];way["natural"="coastline"]
 *     (27.95,-16.98,28.65,-16.05);out geom;' https://overpass-api.de/api/interpreter -o coast.osm.json
 *   node scripts/coast.mjs coast.osm.json
 *
 * The app never asks OpenStreetMap for anything.
 */
import { readFileSync, writeFileSync } from "node:fs";

const METRES = 15; // the simplified line stays this close to the original
const input = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const ways = input.elements.filter((e) => e.type === "way");

// Coastline ways are drawn in one direction, so they join end to start.
const byStart = new Map(ways.map((w) => [w.nodes[0], w]));
const rings = [];
while (byStart.size > 0) {
  const [first] = byStart.keys();
  const ring = [];
  let node = first;
  while (byStart.has(node)) {
    const way = byStart.get(node);
    byStart.delete(node);
    ring.push(...way.geometry.slice(0, -1).map((p) => [p.lon, p.lat]));
    node = way.nodes.at(-1);
  }
  if (node === first) rings.push(ring);
}

const COS = Math.cos((28.3 * Math.PI) / 180);
const plane = ([lon, lat]) => [lon * 111_320 * COS, lat * 111_320];
const area = (ring) =>
  Math.abs(
    ring.reduce((sum, p, n) => {
      const [x1, y1] = plane(p);
      const [x2, y2] = plane(ring[(n + 1) % ring.length]);
      return sum + x1 * y2 - x2 * y1;
    }, 0) / 2,
  );
rings.sort((a, b) => area(b) - area(a));
const island = rings[0];

/** Douglas–Peucker, without recursion. */
function simplify(line) {
  const at = line.map(plane);
  const keep = new Set([0, line.length - 1]);
  const work = [[0, line.length - 1]];
  while (work.length > 0) {
    const [a, b] = work.pop();
    const [dx, dy] = [at[b][0] - at[a][0], at[b][1] - at[a][1]];
    const length = dx * dx + dy * dy;
    let [far, worst] = [-1, METRES];
    for (let n = a + 1; n < b; n++) {
      const [px, py] = [at[n][0] - at[a][0], at[n][1] - at[a][1]];
      const t = length === 0 ? 0 : Math.min(1, Math.max(0, (px * dx + py * dy) / length));
      const distance = Math.hypot(px - t * dx, py - t * dy);
      if (distance > worst) [far, worst] = [n, distance];
    }
    if (far > 0) {
      keep.add(far);
      work.push([a, far], [far, b]);
    }
  }
  return line.filter((_, n) => keep.has(n));
}

const half = Math.floor(island.length / 2);
const line = [...simplify(island.slice(0, half + 1)), ...simplify([...island.slice(half), island[0]]).slice(1, -1)];
const found = {
  source: "© OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright",
  osm_base: input.osm3s.timestamp_osm_base,
  simplified_to_metres: METRES,
  line: line.map(([lon, lat]) => [Number(lon.toFixed(5)), Number(lat.toFixed(5))]),
};
writeFileSync(new URL("../src/coast.json", import.meta.url), `${JSON.stringify(found)}\n`);
console.log(`${rings.length} rings, ${island.length} -> ${line.length} points, ${(area(island) / 1e6).toFixed(0)} km², next ${(area(rings[1] ?? []) / 1e6).toFixed(2)} km²`);
