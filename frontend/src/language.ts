/** The language of the interface. It changes texts only: no request, no state of a page. */

import { useSyncExternalStore } from "react";
import { formats } from "./format";
import de from "./texts/de";
import en from "./texts/en";
import es, { type Texts } from "./texts/es";
import hu from "./texts/hu";
import it from "./texts/it";

/** In the order of the panel. A name is always written in its own language. */
export const LANGUAGES = { es: "Español", en: "English", de: "Deutsch", it: "Italiano", hu: "Magyar" };
export type Language = keyof typeof LANGUAGES;

const TEXTS: Record<Language, Texts> = { es, en, de, it, hu };
const KEY = "tenerifetiempo.locale.v1";

const known = (code: string | null): code is Language => code !== null && Object.hasOwn(LANGUAGES, code);

/** The stored choice, then the first language of the browser that we have, then Spanish. */
export function preferred(stored: string | null, browser: readonly string[]): Language {
  if (known(stored)) return stored;
  return browser.map((tag) => tag.toLowerCase().split("-")[0]!).find(known) ?? "es";
}

function stored(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export interface Words {
  language: Language;
  t: Texts;
  f: ReturnType<typeof formats>;
}
const made = new Map<Language, Words>();
export function wordsOf(language: Language): Words {
  let words = made.get(language);
  if (!words) made.set(language, (words = { language, t: TEXTS[language], f: formats(language) }));
  return words;
}

let chosen = preferred(stored(), navigator.languages ?? []);
const listeners = new Set<() => void>();

export function choose(language: Language): void {
  chosen = language;
  try {
    localStorage.setItem(KEY, language);
  } catch {
    // Forbidden storage: the choice lasts until the page is closed.
  }
  for (const tell of listeners) tell();
}

const subscribe = (tell: () => void) => {
  listeners.add(tell);
  return () => listeners.delete(tell);
};
/** The texts and the formats of the chosen language. */
export const useWords = (): Words => wordsOf(useSyncExternalStore(subscribe, () => chosen));
