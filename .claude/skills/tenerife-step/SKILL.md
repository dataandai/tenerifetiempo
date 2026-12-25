---
name: tenerife-step
description: "Egy következő fejlesztési részfeladat végrehajtása a Tenerife repóban. Használd implementálásra, hibajavításra vagy egy elfogadott mérföldkő folytatására."
argument-hint: "[M1–M5, opcionális feladat]"
---
Feladatkijelölés: $ARGUMENTS

1. A CLAUDE.md, STATUS.md, docs/PLAN.md és a helyi változások alapján válaszd ki a kért, még hiányzó részt. Ha nincs paraméter, az aktuális következik. Ellenőrizd a függőségeket. Hiányzó kezdeti tervjóváhagyásnál a prompts/START.md szerinti dokumentálásig juss el.
2. Olvasd el a releváns szerződést és válassz egy tesztazonosítót. Egy mondatban írd le, minek kell igaznak maradnia meghibásodáskor is.
3. Hozz létre egy bukó tesztet vagy reprodukáld a hibát. Ellenőrizd, hogy megfelelő okból bukik. Írd meg a legkisebb teljes megoldást. Tartsd meg a döntési szabályokat egy helyen. Ne hozz létre üres szolgáltatásokból álló vázat.
4. Futtasd a célzott tesztet, az érintett regressziót és az elérhető statikus ellenőrzéseket. Nézd át a tényleges diffet. Sikertelen ellenőrzésnél javíts, majd ismételj. Külső függőség kiesését ne fedd el észrevétlen mockkal.
5. Új indítási módnál frissítsd a kipróbált parancsokat. Írd be a STATUS.md-be az eredményt és a következő lépést. Elért review-pontnál kövesd a review/PROCESS.md és a review/TEMPLATE.md menetét.

A felhasználó rövid magyar eredményt kapjon a bizonyítékokról és a nyitott kérdésekről. A konkrét parancsok és az érintett fájlok legyenek visszakereshetők.
