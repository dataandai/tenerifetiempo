import type { ReactNode } from "react";
import coast from "./assets/coast.webp";
import night from "./assets/night.webp";
import pine from "./assets/pine.webp";
import { useWords } from "./language";
import type { Scene } from "./scene";

const PICTURES: Record<Scene, string> = { coast, night, pine };

/** One column on a phone, two on a wide screen: what is seen, and what is read. */
export function Page({ visual, children }: { visual: ReactNode; children: ReactNode }) {
  return (
    <main className="page">
      <div className="visual">{visual}</div>
      <div className="content">{children}</div>
    </main>
  );
}

/** Its place is kept free, and stays pale blue if the picture does not arrive. */
export function Picture({ scene }: { scene: Scene }) {
  return (
    <>
      <img key={scene} className="art" src={PICTURES[scene]} alt="" width="1122" height="440" />
      <div className="trim" />
    </>
  );
}

/** Whose clock the times on the page are. */
export function Clock() {
  return <span>{useWords().t.canaryTime}</span>;
}
