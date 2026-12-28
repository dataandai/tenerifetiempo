import { useRef } from "react";
import { choose, type Language, LANGUAGES, useWords } from "./language";

export function LanguagePanel() {
  const { t, language } = useWords();
  const panel = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const close = () => panel.current?.close();
  return (
    <>
      <button
        ref={opener}
        type="button"
        className="lang"
        aria-haspopup="dialog"
        aria-label={`${language.toUpperCase()}, ${t.language}: ${LANGUAGES[language]}`}
        onClick={() => {
          panel.current!.showModal();
          panel.current!.querySelector<HTMLElement>("[aria-pressed=true]")?.focus();
        }}
      >
        <svg width="21" height="21" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M2 12h20M12 2Q3 12 12 22Q21 12 12 2" />
        </svg>
        {language.toUpperCase()}
      </button>
      <dialog
        ref={panel}
        className="panel"
        aria-labelledby="language-title"
        onClose={() => opener.current?.focus({ preventScroll: true })}
        // Only the backdrop is the dialog itself, everything else is inside.
        onClick={(event) => event.target === event.currentTarget && close()}
      >
        <div className="trim" />
        <div className="panel-body">
          <div className="panel-head">
            <h2 id="language-title">{t.language}</h2>
            <button type="button" className="close" aria-label={t.close} onClick={close}>
              ×
            </button>
          </div>
          {(Object.keys(LANGUAGES) as Language[]).map((code) => (
            <button
              key={code}
              type="button"
              className="choice"
              aria-pressed={code === language}
              onClick={() => {
                choose(code);
                close();
              }}
            >
              <span lang={code}>{LANGUAGES[code]}</span>
              <span aria-hidden="true">
                {code === language && "✓ "}
                {code.toUpperCase()}
              </span>
            </button>
          ))}
        </div>
      </dialog>
    </>
  );
}
