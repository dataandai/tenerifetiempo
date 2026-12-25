# Szintetikus elfogadási adatok

A [cases.json](cases.json) kis, adapterfüggetlen bemenet az Opus által elkészítendő tesztekhez. Nem valódi szolgáltatói válasz. Nem tölthető be éles mérési adatként. A neveket, ID-kat és értékeket tesztelésre választottuk. A kész tesztet a saját parser- és adatbázistesztek egészítsék ki.

- Minden V-eset elkülönített, kezdetben üres adatvilág, egyetlen hőmérsékleti streammel. Az `events` szótárban az event_id egyben a forrássor kézbesítési azonosítója. A `deliveries` a szándékosan összekevert vagy ismételt szállítás. Azonos ID ismétlésénél pontosan ugyanaz a tartalom érkezik.
- `at` a mérési idő UTC-ben. `v` a közölt érték lexémája. A státusz raw, validated vagy withdrawn. `revision` kizárólag a versioned mód dokumentált, hiteles monoton forrásverzióját jelöli. A visszavonás egy célzott forrástény. A tesztben minden ilyen esemény jogosult.
- `expected.by_time` értéke időpontonként az elvárt állapot és az eredeti szöveg vagy null. A `latest_at` ehhez a térképhez ad kulcsot, konfliktus és visszavonás esetén is. A frissességi UI-szabályt itt nem alkalmazzuk. A `facts` az egyedi üzleti tények száma. A `source_rows` az egyedi event_id-k száma. Két külön receipt ugyanazt a tényt is bizonyíthatja.
- Futtasd az eredeti és a fordított sorrendben, továbbá minden rövid, egyedi eseménysor összes permutációjával, rögzített véletlen ismétlésekkel. A végállapot egyezzen. Az auditnapló tényleges sorrendje nem összehasonlítási kulcs.
- A `local_times` zóna nélküli helyi bemenetekhez mutat érvényes UTC-jelölteket. Nulla vagy két jelölt esetén nincs önkényes választás. A `calendar_days` esetei folyamatosan üzemelő, tízperces streamre vonatkoznak.
- A `tokens` a numerikus JSON-token szövegének megőrzését, az üres validált értéket és a nullát teszteli. A `body` mezőt önálló JSON-dokumentumként add át a parsernek. Szintetikus séma, ne feltételezd a valódi API-ról.
- Ha egy elvárt eredményt hibásnak tartasz, mutass minimális ellenpéldát a szerződésre. A tesztadat átírásával nem szabad eltüntetni egy implementációs hibát.
