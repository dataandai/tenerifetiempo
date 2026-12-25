# Kinek mikor mi a feladata?

Ádám dönt a termékről és az R0 utáni indulásról. Opus írja a kódot, futtatja a teszteket, reprodukálja a hibákat és készíti az átadásokat. ChatGPT / Codex Ádám külön kérésére, hozzáférhető GitHub PR vagy átadott forrás alapján végez független felülvizsgálatot. Nincs automatikus repofigyelés, önálló kapcsolat a két munkamenet között vagy előre megadott jóváhagyás.

## A független ellenőrzés hatóköre

| Pont | Mit vizsgál ChatGPT / Codex? | Mit készít elő Opus? |
|---|---|---|
| R0 | Hűség az eredeti célhoz, bizonytalan API-állítások, környezet, első megvalósítható szelet | Forrástények, korlátok, 3 első feladat, első piros teszt terve |
| R1 | Idő, sorrendiség, állapotgép, konkurens első írás, értékalak, üzleti azonosság | Migráció, döntési függvény, V01–V12, T01–T05, két sorrend összehasonlítása |
| R2 | Aszinkron hibaágak, lease, TX1, visszanyomás, hiányfelderítés, élő időalap | T06–T10, T14 próba, tisztított trace, katalógusállapot, egyik mérés útja |
| R3 | Valódi Kafka/Flink bekötés, crash, offset, checkpoint, replay, egyeztetés | T11–T15, futó komponensek verziói, korrelált események, előtte/utána állapot |
| R4 | DB → API → telefon egyezés, offline kor, szélsőértékek, képernyőtervek | T16–T18, 360 és 390 px-es képek, saját idő és pontos lexéma bizonyítéka |
| R5 | Helyreállíthatóság, forrásjogok, választható adapterek, maradék kockázat | T19–T21, teljes regresszió, restore-jegyzőkönyv, publikálhatósági lista |

A legfontosabb korai ellenőrzés R1, a legnagyobb integrációs kockázat R3. Ha Ádám csak néhány pontra kér külső review-t, ezek és az R5 legyenek elsők. A többi átadás akkor is hasznos a következő beszélgetésnek.

## Átadás menete

1. Opus a [sablon](TEMPLATE.md) alapján elkészíti az adott review/Rn.md fájlt. Nagy log helyett adjon rövid, tisztított eredményt és újrafuttatható parancsot. A helyi, még commitolatlan módosításokat nevezze meg. Az azonosító már létező kód-commitra mutasson, vagy külön jelezze, hogy munkafáról van szó. A végleges PR head SHA átadáskor közölhető, a fájl ne hivatkozzon önmaga még nem létező commitjára.
2. Ádám a [review prompttal](../prompts/REVIEW.md) együtt átadja a forrást vagy a hozzáférhető diffet. A reviewer jelzi a látott verziót, az önállóan futtatott teszteket és a bizonyítás korlátait.
3. Opus az eredményeket reprodukálja. Hibánál előbb bukó teszt, majd javítás, újrafuttatás és rövid válasz. Ha vitatja a findingot, adjon ellenpéldát. A review-t végző ügynök nem írja át párhuzamosan a kódot.
4. Ha a vélemény még nem érkezett meg, R0 jóváhagyása után önállóan folytatható a biztonságos munka. A reviewer státusza maradjon „nincs külső értékelés”. A kódoló nem hagyhatja jóvá saját maga nevében a külső review-t.

## Prioritások

- **P0** — adatvesztés, téves szám jóként, sérülő ledger, titok kiszivárgása. Izoláld az érintett utat, őrizd meg a bizonyítékot, javíts és tesztelj.
- **P1** — súlyos, ismételhető helyreállítási, idő- vagy konzisztenciahiba. Javításig az érintett funkció nem kész.
- **P2** — részleges hiány, gyenge teszt, követhetőségi vagy használati hiba. Legyen felelőse és konkrét következő lépése.
- **P3** — szabadon mérlegelhető egyszerűsítés, stílus vagy későbbi fejlesztés.

A külső álláspont lehet elfogadható, javítás szükséges vagy nem ellenőrizhető. Hozzáférés hiányában az utóbbit használd. A változtatásokhoz mindig a legfrissebb vizsgált kódállapotot add meg.
