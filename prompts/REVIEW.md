# Ádám üzenete ChatGPT / Codex részére

~~~text
Kérlek, végezd el a Tenerife projekt [R-szám] független review-ját.
Repo/PR vagy csatolt állapot: […]
Bázis és vizsgált commit, ha van: […]
Átadás: review/R….md
A repo review/PROCESS.md és docs/TESTS.md szerinti elvárásokat vesd össze a valódi diff-fel, a tesztekkel és a bizonyítékokkal. Elsősorban az észrevétlen hibás adatot, az időt, a sorrendet, az idempotenciát és a helyreállítást keresd. Ne fogadd el bizonyítéknak pusztán a kódoló összefoglalóját. Minden találathoz adj fájlt, helyet, konkrét ellenpéldát, hatást és regressziós tesztet. Írd meg, mit tudtál önállóan ellenőrizni és mihez nem fértél hozzá. Adj külön rövid, Opusnak bemásolható javítási feladatot. A kódot Opus módosítja.
~~~

Privát repónál a link önmagában kevés lehet. Ha nincs hozzáférés, adj át titokmentes forrás-ZIP-et és lehetőség szerint a két állapot közti diffet, valamint az ellenőrzési parancsok tisztított kimenetét. Ne küldj .env fájlt, adatbázismentést, személyes koordinátákat vagy API-kulcsot.
