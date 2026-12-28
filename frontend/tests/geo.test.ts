import { expect, test } from "vitest";
import { distanceText, grouped, metresBetween, toPlace, toPlane, touch } from "../src/geo";
import { BOX, CLOSEST, nearest, SQUARE } from "../src/MapPage";
import coast from "../src/coast.json";
import { snapshot } from "./fixtures";

// Reference: GeographicLib, WGS84 geodesic.
test.each([
  [28.40657674111988, -16.514323028739682, 28.346523, -16.570326, 8627.156],
  [28.0, -16.65, 28.58, -16.13, 82059.103],
  [28.37, -16.92, 28.37, -16.11, 79399.168],
  [28.3, -16.5, 28.3005, -16.5, 55.412],
])("distance %s %s – %s %s", (lat1, lon1, lat2, lon2, metres) => {
  const found = metresBetween({ lat: lat1, lon: lon1 }, { lat: lat2, lon: lon2 });
  expect(Math.abs(found - metres)).toBeLessThan(1.5);
});

test("distances are written without false precision", () =>
  expect([4, 840, 994, 996, 4249, 9940, 9960, 37400].map(distanceText)).toEqual([
    "0 m",
    "840 m",
    "990 m",
    "1.0 km",
    "4.2 km",
    "9.9 km",
    "10 km",
    "37 km",
  ]));

test("the plane and back", () => {
  const found = toPlace(toPlane({ lat: 28.5, lon: -16.2 }));
  expect(found.lat).toBeCloseTo(28.5, 9);
  expect(found.lon).toBeCloseTo(-16.2, 9);
});

const places = snapshot().stations.map(({ station }) => ({
  id: station.station,
  ...toPlane({ lat: Number(station.latitude), lon: Number(station.longitude) }),
}));

test.each([1, 4, 8, 20, 60])("at %s px/km no boxes overlap and nobody is lost", (scale) => {
  const points = places.map((p) => ({ id: p.id, x: p.x * scale, y: p.y * scale }));
  const groups = grouped(points, BOX, SQUARE);
  expect(groups.flatMap((g) => g.members.map((m) => m.id)).sort()).toEqual(
    places.map((p) => p.id).sort(),
  );
  for (const [n, a] of groups.entries())
    for (const b of groups.slice(0, n))
      expect(touch(a, b, BOX, SQUARE)).toBe(false);
  // A number stands only where its instrument stands.
  for (const { x, y, members } of groups)
    if (members.length === 1) expect({ x, y }).toEqual({ x: members[0]!.x, y: members[0]!.y });
});

test("a group stands in the middle of its members", () => {
  const points = [{ x: 0, y: 0 }, { x: 30, y: 0 }, { x: 12, y: 30 }, { x: 500, y: 0 }];
  expect(grouped(points, BOX, SQUARE).map(({ x, y, members }) => [x, y, members.length])).toEqual([
    [14, 10, 3],
    [500, 0, 1],
  ]);
});

test("close enough only close neighbours share a point", () => {
  const points = places.map((p) => ({ ...p, x: p.x * CLOSEST, y: p.y * CLOSEST }));
  const groups = grouped(points, BOX, SQUARE).filter((g) => g.members.length > 1);
  // Two networks at one airport, and the air quality stations of Santa Cruz.
  for (const { members } of groups)
    for (const a of members)
      for (const b of members)
        expect(Math.hypot(a.x - b.x, a.y - b.y) / CLOSEST).toBeLessThan(1); // kilometre
  // Two stations of the Cabildo never do.
  for (const { members } of groups)
    expect(members.filter(({ id }) => /^\d/.test(id)).length).toBeLessThan(2);
});

test("the nearest station counts even without a value", () => {
  const sites = snapshot().stations.map((s) => ({
    ...s,
    place: { lat: Number(s.station.latitude), lon: Number(s.station.longitude) },
  }));
  const viento = sites.find((s) => s.station.station === "60")!;
  const found = nearest({ lat: viento.place.lat + 0.001, lon: viento.place.lon }, sites)!;
  expect([found.site.station.station, found.site.latest]).toEqual(["60", null]);
  expect(found.metres).toBeCloseTo(110.8, 0);
});

test("every station stands on the land of the drawn coast", () => {
  const inside = (lon: number, lat: number) => {
    let found = false;
    coast.line.forEach(([x1, y1], n) => {
      const [x2, y2] = coast.line.at(n - 1)!;
      if (y1! > lat !== y2! > lat && lon < ((x2! - x1!) * (lat - y1!)) / (y2! - y1!) + x1!)
        found = !found;
    });
    return found;
  };
  const wet = snapshot().stations.filter(
    ({ station }) => !inside(Number(station.longitude), Number(station.latitude)),
  );
  expect(wet).toEqual([]);
});
