# Ändringslogg

Varje version av **tjänsten** och **integrationen**, vad som ändrades och varför. Versionen
står i `config.py` (`VERSION`) och visas i gränssnittets överkant; HACS visar samma nummer för
integrationen (`custom_components/vatten_kamera/manifest.json`). Testerna ser till att de två
aldrig glider ifrån varandra.

Filen finns **för att ändringarna inte ska leva bara i en chatt**: en lång konversation
komprimeras till en sammanfattning, och då är detaljerna borta. Här ligger de kvar,
versionsvis, och följer med i varje `git pull`.

Nyast överst. Datum är svenska.

---

## 0.33.1 — 2026-12-23

**En sparad inställning gäller utan omstart — på riktigt.**

* **Felet**: gränssnittet skriver inställningarna till `.env` och säger att de gäller från
  nästa läsning. Men tjänsten läste `.env` bara när den startade, så ändringen gällde först
  efter en omstart. Märktes när enheten (`UNIT=l`) sparades och läsningen efter fortfarande
  saknade enhet.
* **Rättelsen**: `load_config()` läser om `.env` varje gång, och tjänsten laddar om
  inställningarna mellan läsningarna. En rad som tas bort ur `.env` får sitt standardvärde
  igen. Det som systemd eller skalet sätter vinner fortfarande över `.env`, som förut.

---

## 0.33.0 — 2026-12-23

**Nytt gränssnitt.**

* **Varför**: allt låg i en lång sida med hopfällda paneler. Det viktiga — värdet, om
  pumpen spolar, vad kameran ser — syntes inte direkt, och kalibreringen var gömd.
* **Meny med fem vyer**: Översikt, Kalibrering, Anslutningar, Inställningar och Logg. Vyn
  står i adressens #-del (`/#kalibrering`), så den går att bokmärka. På mobilen ligger
  menyn överst.
* **Översikt**: värdet stort, med en mätare mot det högsta värdet i historiken (= efter en
  spolning). En gul banderoll när pumpen spolar, med hur länge den hållit på. Bilden från
  senaste läsningen — under en spolning spolningssidan. Fyra statusrutor: kameran,
  rutnätet, Home Assistant och läckagelarmet. Grafen har spolningarna som gula streck och
  perioder från 6 timmar till 30 dygn. Spolningarna står i en tabell med före → efter,
  hur länge den pågick och om den är klar.
* **Kalibrering**: rutorna dras som förut. Nytt: en stapel per ruta för hur säkert den
  läser, en varning när displayen ligger nära bildkanten (då räddar ingen
  autokalibrering en ny rubbning), och vad autokalibreringen senast gjorde
  (`notering` i `/api/calibration`).
* **Kalibreringsvyn känner igen spolningssidan**: under en spolning stod det förut
  "flytta rutan" fast rutorna satt rätt. Nu står det att displayen visar spolningssidan.
* **Anslutningar**: Home Assistant med automationen för spolningsnotisen och en
  kopieringsknapp, kameran med sina knappar, tjänsten, MQTT och Telegram direkt.
* **Loggen** visar den senaste raden längst ned och följer med.

---

## 0.32.0 — 2026-12-23

**Notisen kan skickas från Home Assistant.**

* **Varför**: Telegram finns ofta redan i Home Assistant, och då är det där notisen hör
  hemma — tillsammans med alla andra notiser, utan en andra bot.
* **HACS-integrationen skickar händelsen `vatten_kamera_spolning_klar`** när en spolning
  blir klar, med `text` (färdig notis), `klar`, `borjade`, `fore`, `efter`, `enhet`,
  `minuter`, `kalla`, antalet spolningar och `bild_url`. En automation med
  `telegram_bot.send_photo` skickar den med bilden — exemplet står i README.
* **En gång per spolning**: integrationen kommer ihåg den senaste klara spolningen. Första
  hämtningen efter en omstart av HA skickar ingen händelse, så en gammal spolning ger
  aldrig en notis.
* **Tjänsten** skriver den senaste klara spolningen i `senaste_klar` i `/api/latest` och
  `/api/health`, med den färdiga texten.
* Telegram direkt från tjänsten finns kvar för den som inte har HA — den är bara på när
  token och chatt-id är ifyllda.
* Nya tester för händelsen (en gång, inte efter omstart, en äldre tjänst utan fältet) och för
  `senaste_klar`. **290 tester gröna.**

## 0.31.1 — 2026-12-23

**Autokalibreringen klarar en kamera som flyttat sig mitt under en spolning.**

* **Felet**, sett samma dag: saltet fylldes på medan pumpen spolade, och kameran flyttade sig
  ~15 px nedåt. Med det gamla rutnätet hamnade strecket på spolningssidan (`3-44`) i
  segment *e* i stället för mittsegmentet, så spolningen kändes inte igen — och
  autokalibreringen kastade ett korrekt uppmätt rutnät, eftersom den bara godkände ett
  rutnät som hittar 02:00 och ett värde. Under en spolning finns inget av dem.
* **Nu godkänns också spolningssidan** som bevis: ser det nya rutnätet strecksidan i minst
  tre bilder, och det gamla inte gjorde det, sparas det nya. Mätt på bilden från i dag: det
  uppmätta rutnätet (22 px drift) läser `3-44` och känner igen spolningen.
* **En läsning slutar efter tre minuter utan 02:00** (`UTAN_SPOLTTID_S`). Sidan visas en gång
  i minuten när allt fungerar; syns den inte på tre varv spolar pumpen eller har kameran
  flyttat sig, och då hjälper det inte att titta resten av `WINDOW_S`. Autokalibreringen
  får försöka direkt med bilderna som finns.
* Nya tester för båda. **283 tester gröna.**

## 0.31.0 — 2026-12-23

**Notis i Telegram när en spolning är klar.**

* **Vad som saknades**: tjänsten såg när pumpen spolade, men det syntes bara om man tittade
  i gränssnittet eller i Home Assistant. Nu kan en notis gå till Telegram när spolningen är
  klar — med värdet efter och före, ungefär hur länge den pågick, och bilden av displayen.
* **Direkt till Telegram**, via Bot API och `requests` (som redan fanns). Home Assistant
  behövs inte, och notisen kommer även när HA ligger nere.
* **När är spolningen klar?** En spolning som syntes på displayen (`sida`) är klar vid
  första lästa värdet efter strecket. En spolning som hittades via värdehoppet (`hopp`) är
  klar redan när den bokförs. Raden i `spolningar.jsonl` får `klar`, `efter`, `fore`,
  `minuter` och `notis`. Har ett värde lästs emellan avslutas den inte i efterhand, så
  spolningar från före den här versionen ger inga notiser.
* **En gång per spolning**: notisen markeras som `skickad`. Gick den inte fram provas den
  igen vid nästa läsning, i upp till två timmar. Går bilden inte att skicka skickas texten
  ensam.
* **Inställningarna** `TELEGRAM_BOT_TOKEN` (hemlig), `TELEGRAM_CHAT_ID`, `TELEGRAM_ENABLED`
  och `TELEGRAM_PHOTO` finns under **Telegram** i gränssnittet och i `.env.example`.
  Kortet **Telegram** har knappen **Testa Telegram**, som skickar en testnotis — eller, om
  chatt-id:t saknas, visar vilka chattar som skrivit till boten. `/api/test/telegram` gör
  samma sak.
* **Token syns aldrig**: den sitter i adressen till API:t, och `requests` skriver ut
  adressen vid nätverksfel. Varje feltext tvättas innan den loggas eller visas.

**Rättat: en läsning under en spolning tittade i 30 minuter.**

* **Felet**, sett 2026-12-23: en läsning som startade 13:25 medan pumpen spolade tittade hela
  `WINDOW_S` (1800 s) utan resultat. Läsningen slutar tidigt när den sett spolttiden 02:00
  och värdet efter den — men under en spolning visar displayen bara klockan och
  strecksidan, aldrig 02:00. Under de 30 minuterna stod alla andra läsningar still, och
  *spolning pågår* syntes först när fönstret var slut.
* **Nu** slutar läsningen när den sett strecksidan i sex bilder (`SPOLNING_STOP_FRAMES`,
  ett drygt varv, ~20 s). Några enstaka strecksidor räcker inte, så en toning kan inte
  avbryta en vanlig läsning.

**Rättat: loggen fylldes med *en lasning paga redan*.**

* **Felet**: tog en läsning från **Läs nu** (eller HA-knappen) längre tid än
  `EVERY_MINUTES`, hoppade den schemalagda läsningen över, som den skulle, men tiden för
  nästa läsning flyttades inte fram. Den låg kvar i det förflutna, så slingan försökte igen
  direkt: tusentals varningar i sekunden, och en processorkärna som gick för fullt, tills
  den andra läsningen var klar. 2026-12-23 blev det **370 000 rader på sju minuter**, och
  journald fick strypa loggen.
* **Nu**: en överhoppad läsning räknar takten från när den hoppade över, så nästa försök
  kommer ett helt intervall senare. Den andra läsningen ger ju ett färskt värde ändå.
* Nya tester för texten, bilden, att texten skickas ensam när bilden inte går, att token
  aldrig syns i ett fel, att chatt-id:t hittas, när en spolning blir klar (och inte blir
  klar två gånger eller i efterhand), att notisen skickas en gång och provas igen, och för
  slingan som inte får snurra och läsningen som ska sluta titta under en spolning.
  **281 tester gröna.**

## 0.30.0 — 2026-11-07

**Spolningarna syns och räknas.**

* **Vad som saknades**: värdet är *liter kvar innan spolning*, men tjänsten visste inte när
  pumpen faktiskt spolade. Under spolningen visar displayen en annan sida i stället för
  värdet, så körningen misslyckades med *för få eniga läsningar* — och det såg ut som ett
  fel trots att allt var som det skulle.
* **Mätt 2026-11-07** kl. 10:45–11:35, medan pumpen spolade: displayen växlade mellan
  klockan (`11:45`) och en sida som `3-40` — ett **streck i den andra sifferpositionen**,
  där de vanliga sidorna har en siffra. Av 116 bilder från spolningen var 55 strecksidan,
  och av 555 äldre bilder (september–oktober) var **ingen** det. Strecket är alltså
  spolningens egen sida, inte en felläsning.
* **Körningen känner igen strecket**: mittsegmentet lyser och högst kanten mot grannsiffran
  utöver det (en siffra som tonar ut lyser i flera segment). Tre bilder krävs, så en toning
  mellan två sidor kan inte förväxlas med en spolning. Då skriver körningen
  *spolning pågår — värdet läses när spolningen är klar* i stället för ett fel, och
  autokalibreringen hoppar över körningen: det finns inget värde att kalibrera mot.
* **Räkningen**: värdet hoppar upp igen när pumpen har spolat (från nästan noll till full
  kapacitet), och hoppet är kvittot på en spolning — även i efterhand. Både strecksidan och
  hoppet bokförs i `spolningar.jsonl`, och de är **samma spolning** om de ligger nära
  varandra i tid (`FLUSH_DEDUP_HOURS`), så antalet blir rätt. Ett hopp under
  `FLUSH_MIN_RISE` räknas inte: en felläsning ger några hundradelar, en spolning ger minst
  en halv enhet. En spolning som står kvar på displayen utan att värdet kommer tillbaka
  emellan räknas inte om — först när ett värde lästs igen kan en ny spolning börja.
* **Gränssnittet** har en panel **Spolningarna** (antalet, antalet i dag, tiden för varje),
  en varning **Spolning pågår** medan det håller på — med **bilden av displayen** så att
  spolningen går att se — antalet under värdet och ett streck vid tidsaxeln i grafen.
  `/api/spolningar` svarar med listan, och `/api/health` har `spolning`,
  `spolningar_totalt`, `spolningar_idag` och `senaste_spolning`.
* **Home Assistant**: `sensor.vatten_kamera_spolningar` (totalt, med `idag` och `senaste`) och
  `binary_sensor.vatten_kamera_spolning` (på under tiden).
* **Inställningarna** `FLUSH_MIN_RISE` (0,20) och `FLUSH_DEDUP_HOURS` (6) finns i `.env` och
  under **Spolningen** i gränssnittet.
* Nya tester för strecket (även en tonande siffra, som inte får räknas), för sidan och
  hoppet som en spolning, för dedup-fönstret, för att en körning under en spolning inte
  kalibrerar om och för de nya entiteterna. Dessutom provades igenkänningen mot de sparade
  bilderna från den verkliga spolningen: **55 av 55 strecksidor hittades, 0 av 61
  klock-/värdesidor förväxlades**. **253 tester gröna.**

## 0.29.0 — 2026-10-19

**Automatisk omkalibrering när kameran har rubbat sig.**

* **Felet**: kameran kan flytta sig några pixlar — till exempel när saltbehållaren fylls. Då
  pekar mätfönstren utanför siffrorna, spolttiden `02:00` läses som `02:90` och värdesidans
  siffror tappar konfidens. Körningen får inget värde, och ingenting händer förrän någon
  kalibrerar om för hand. Mätt 2026-10-19: rutnätet hade drivit ~8 px åt vänster och ~6 px
  upp sedan 2026-10-07; `02:00` lästes som `02:90` och värdesidan fick konfidens 0,07–0,10.
* **Nu mäter tjänsten om rutnätet själv** när en körning inte får fram ett värde
  (`AUTO_CALIBRATE=true`, standard). Mätningen görs ur körningens egna bilder, så kameran
  behövs inte igen. Det nya rutnätet **sparas bara om det ger ett giltigt värde i samma
  bildserie** — det måste hitta spolttiden `02:00` och läsa värdesidan efter den. Annars
  behålls det gamla rutnätet, så en dålig bildserie kan inte förstöra en fungerande
  kalibrering. Vid lyckad omkalibrering publiceras värdet direkt, och nästa körning läser
  med det nya rutnätet.
* **Skydden**: minsta drift 2 px (mindre är mätbrus), det nya rutnätet måste ligga inom
  `CALIBRATION_ROI`, och högst 24 av körningens sidor mäts om. Rutnätets not i
  `calibration.json` säger när och varför det ändrades; `latest.json` har fältet
  `kalibrering` när en körning kalibrerade om.
* **Inställningen** finns i gränssnittet under **Displayen** och i `.env` som
  `AUTO_CALIBRATE`.

## 0.28.1 — 2026-10-07

**Kalibreringsvyn visar en skarp bild — och MQTT går att stänga av i gränssnittet.**

* **Kalibreringsbilden var en tidstack**: "Ny bild" lade de åtta bilderna ovanpå varandra (den
  ljusaste pixeln av varje) och visade resultatet. Alla displayens sidor syntes då samtidigt,
  vilket gjorde att en siffra kunde se dubbeltecknad eller utdragen ut — även när kameran
  lämnade ifrån sig en skarp bild. Vyn visar nu **den skarpaste enskilda bilden**
  (Laplacian-varians), medan rutorna fortfarande provas mot hela serien. Raden under bilden
  säger hur många bilder den valdes ur.
* **Bevisbilden är större och klickbar**: bilden bredvid värdet visas i upp till 260 px höjd och
  går att klicka på för att öppna i full storlek.
* **MQTT gick inte att stänga av i gränssnittet**: `MQTT_ENABLED` lästes av `config.py` men
  saknades bland gränssnittets fält, så den gick bara att ändra i `.env`. Fältet finns nu under
  **MQTT** och styr både publiceringen och "Testa MQTT".

**Driftnot 2026-10-07** (inställningar, inte kod): efter saltpåfyllningen slutade läsningen ge
värden — rutnätet mättes om (`92x96` px mot tidigare `95x100`) och läsprofilen sattes till
`gain=8, slutare=1/25`. Slutaren var det avgörande: **1/100 s gav synligt flimmer** (flicker
52,8 i mätningen) eftersom den bara fångar en halv 50 Hz-cykel, medan 1/25 s ger 0,2. Med
1/100 blev konfidensen 0,06 — med 1/25 blev den 0,77, och en riktig körning gav `1.32`.

## 0.28.0 — 2026-09-29

**En missad läsning släcker inte värdet — varken i gränssnittet eller i Home Assistant.**

* **Felet**: en körning som inte fick något värde skrevs rakt in i `latest.json` med
  `value: null`. Gränssnittet visade `–` med texten "for fa eniga lasningar", och
  `sensor.vatten_kamera_niva` blev **unknown** i Home Assistant — allt såg dött ut, trots att
  tjänsten mätte bra (129 av 131 körningar det dygnet). Mätt 2026-09-29 06:35: en enda körning
  missade (sidan `052` fick konfidens 0.25 mot kravet 0.35 — samma sida hade 0.61 tio minuter
  tidigare) och värdet försvann.
* **Nu står det senaste värdet kvar**: `write_status` behåller värdefälten (`value`, `numeric`,
  `display`, `read_at`, `bild`, flödet …) när en körning missar, och den missade körningen
  beskrivs i `senaste_forsok` i stället. Bara ett nytt värde byter ut det gamla.
* **Nycklarna skiljer på värde och försök**: `ok` = "finns ett värde att visa",
  `lasning_ok` = "den senaste körningen gav ett värde", `senaste_forsok` = tid, fel och
  bildantal för den senaste körningen. `/api/health` har `lasning_ok` och `senaste_forsok`.
* **Home Assistant**: nivån behåller sitt värde (entiteten blir inte unknown av en missad
  körning), `binary_sensor.vatten_kamera_lasning_ok` följer `lasning_ok` (den sensorn finns
  just för att visa en miss), och alla entiteter får attributen `senaste_forsoket_ok`,
  `senaste_forsoket_tid` och `senaste_forsoket_fel`.
* **Gränssnittet** visar värdet som vanligt och en rad under det: "Senaste försöket (06:35)
  gav inget värde: … — värdet ovan är det senaste som gick att läsa, och tjänsten fortsätter
  läsa." `–` visas bara när inget värde någonsin lästs.
* **`PUBLISH_TO=av` fungerade inte**: `_publish_target` i `config.py` kände inte igen `av` och
  gjorde om det till `auto`. Varje körning försökte därför MQTT och skrev en felrad i loggen
  ("varken MQTT … eller Home Assistant … svarar") trots att ingen publicering var önskad.
* Nya tester: värdet står kvar vid en miss, ett nytt värde byter ut det gamla, health skiljer
  på värde och försök, och binärsensorn måste läsa `lasning_ok` (läst som syntaxträd, så en
  kommentar inte kan lura testet). **222 tester gröna.**

## 0.27.0 — 2026-09-27

**En avbruten körning publicerar inget värde — och att bara öppna panelen stör inte läsningen.**

* **Felet**: en körning som avbryts för att gränssnittet ska kalibrera hinner inte se hela sidvarvet.
  Utan spolttidssidan `02:00` går värdesidan och flödessidan inte att skilja åt — båda kan visa `0.00`
  — och röstningen publicerade då **flödessidan som värde**. Mätt 27/9: körningen 13:58 avbröts efter
  13 bilder och publicerade `0.00` fast displayen visade 1.30.
* `far_publicera()`: är körningen avbruten och spolttidssidan inte sedd publiceras **inget**, och raden
  i historiken säger varför. Är värdet redan fångat efter `02:00` publiceras det som vanligt.
* **Att bara öppna panelen rör inte kameran**: `GET /api/calibration` tar bara bilder när ingen läsning
  pågår — annars svarar den "en läsning pågår, öppna panelen igen om en stund". Det är bara **Ny bild**
  och **Mät automatiskt** som tar över kameran (och väntar tills läsningen släppt).
* Två nya tester — och det ena fångade direkt en bugg i den nya vyn (den ritade vidare utan bild).
* Den felaktiga raden (`0.00`) togs bort ur historiken i containern, så grafen inte visar ett dyk som
  aldrig hände.

## 0.26.0 — 2026-09-27

**Utsnittet växer bara när det behövs — och notisen säger vad som gjordes.**

* `CALIBRATION_ROI` behandlades som "minst 48 px luft runt rutorna", så den växte några pixlar varje
  gång man tryckte Spara (första gången: 985 → 981). Nu vidgas den **bara** när en ruta hamnar
  utanför utsnittet — annars står den still. Den krymps fortfarande aldrig.
* Notisen i `calibration.json` skiljer på "mätt fram i gränssnittet" och "flyttat i gränssnittet",
  så filen berättar vad som gjordes.
* Nytt test: att utsnittet står still när rutorna ryms.

## 0.25.0 — 2026-09-27

**Kalibreringspanelen skiljer på värde och tidssida — och säger vad som är fel.**

* Displayen visar fyra slags sidor: klockan, spolttiden `02:00`, värdet och flödet. På en tidssida
  lyser **alla fyra** positionerna, och då är läsningens konfidens 0 (på en värdesida ska första
  positionen vara släckt). Panelen skrev därför "rutorna pekar fel" trots att siffrorna lästes med
  konfidens 0.90-0.98.
* Svaret skiljer nu på `sida: värde | tid | okänt`. En tidssida visas **dämpad** med texten
  "siffrorna läses säkert - displayen visar en tidssida (13.36). Ta 'Ny bild' för att se en
  värdesida." — rutorna sitter ju rätt, det finns bara inget värde på den sidan.
* Är en siffra svag står det **vilken** och hur svag: "position 3 läser '3' med konfidens 0.13 —
  flytta den rutan" i stället för ett allmänt felmeddelande.
* Nytt test för just tidssidan.

## 0.24.0 — 2026-09-27

**Kalibreringen tar kameran för sig själv — och en läsning som letar förgäves släpper.**

* Kameran (2014 års modell) svarar bara **en klient i taget**. När en läsning pågick samtidigt som
  man kalibrerade svarade den `Connection aborted`, och båda tog dubbelt så lång tid: "Mät
  automatiskt" kunde hålla på i minuter i stället för en halv minut.
* Ny avbrottsflagga i `pipeline.py` (`begar_avbrott()`): bildslingan tittar efter den mellan
  bilderna och avslutar körningen snällt. Gränssnittet ber om avbrott och väntar (upp till 30 s) på
  att kameran blir ledig innan det tar sina egna bilder. Flaggan nollställs när en ny körning börjar.
* En körning som avbryts skriver sin rad i historiken som vanligt (inget värde den gången) — den
  läste ju inget, och det ska synas.
* Två nya tester: att slingan släpper kameran på begäran, och att väntan ger upp när tiden är slut.

## 0.23.0 — 2026-09-27

**Alla paneler går att stänga — och är stängda när man kommer in.**

* Värdets utveckling, Rutan som ser siffrorna, Status och tester, Inställningar och Logg ligger nu i
  hopfällbara paneler (webbläsarens egna `details`/`summary`, ingen extern kod). Bara värdet med
  bevisbilden är öppet när sidan laddas — öppnar man en panel är den öppen tills man laddar om.
* Panelen **Rutan som ser siffrorna** ritar om bilden när den öppnas (en stängd panel har ingen
  bredd, så rutorna skulle annars hamna snett), liksom grafen.
* Varningen för saknad kalibrering pekar nu på panelen och **Mät automatiskt** i stället för på
  kommandoraden.

## 0.22.0 — 2026-09-27

**Rutan som ser siffrorna kan flyttas i gränssnittet.**

* Kameran sitter i en källare och får en knuff när saltet fylls på. Då pekar rutnätet
  (`cell_boxes` i `calibration.json`) fel och inget värde publiceras — och att rätta till det krävde
  att man mätte på en annan maskin och kopierade in filen i containern.
* Ny panel **"Rutan som ser siffrorna"**: bilden av displayen med de fyra rutorna ovanpå. Bilden är
  en **tidsstack** (den ljusaste pixeln av flera bilder), så att en siffra syns i varje position —
  på värdesidan är första positionen ju släckt.
* **Dra i en ruta** (eller markera den och använd piltangenterna; skift tar tio steg) och tryck
  **Spara & läs**. Rutan blir grön, gul eller röd beroende på vad siffran under den läser
  (säker / osäker / går inte att läsa), och panelen visar varje positions tecken och konfidens.
  "Flytta alla fyra samtidigt" är på som standard — kameran rubbas ju som en helhet.
* **Mät automatiskt** mäter fram rutnätet i färska bilder (samma väg som `main.py calibrate`) och
  sparar det. **Ny bild** tar en ny tidsstack, **Ångra** läser om det sparade.
* Hamnar en ruta utanför utsnittet (`CALIBRATION_ROI`) vidgas utsnittet automatiskt vid sparandet —
  annars klipps siffran bort innan rutan ens får se den — och `CALIBRATION_ROI` skrivs också till
  `.env`, eftersom verktygen mäter mot den.
* Nya vägar i API:t: `GET /api/calibration`, `GET /api/calibration/bild`,
  `POST /api/calibration` (spara), `POST /api/calibration/ny` och `POST /api/calibration/mat`.
  De skriver till `calibration.json` — samma fil som verktygen — så nästa läsning använder de nya
  rutorna utan omstart.
* Sex nya tester mot syntetiska bilder (ingen kamera inblandad).

## 0.21.0 — 2026-09-27

**Ett värde med en tvåa i sista siffran kunde inte publiceras alls.**

* Displayens tvåa har sitt översta streck förskjutet åt höger: det börjar först vid x 0.36 i cellen,
  medan en nolla och en trea börjar redan vid x 0.16-0.34. Mätfönstret för översta strecket låg på
  x 0.18-0.45 och täckte då bara ~33 % av tvåans streck → 75:e percentilen hamnade på den mörka
  delen, tvåan mättes `a=0.26` i stället för 1.0 och fick konfidens **0.34** — precis under
  `MIN_CONFIDENCE` (0.35). Värdet `1.32` lästes alltså rätt men publicerades aldrig, och flödet
  kunde inte heller användas (inget värde att jämföra mot).
* Fönstret ligger nu på x 0.34-0.48 — mitt i cellen, där tvåans, fyran och treans streck finns.
  Det får inte gå längre åt höger: där börjar ettans stapel (x 0.68 på den verkliga displayen,
  x 0.52 i testritarens geometri) och tänds fönstret läses ettan som en sjua.
* Mätt med `tools/probe_cell.py` mot den nya bildserien, och verifierat att `tools/check_digits.py`
  fortfarande ger **80 av 80** kända siffror rätt, ingen under 0.5.
* Efter fixen läses tvåan med konfidens **0.70-0.79** (var 0.34) och ettan ligger kvar på 0.83-0.87.

## 0.20.0 — 2026-09-27

**Tjänsten kraschade i en evig omstartsslinga så fort ingen sida gick att läsa (minnet tog slut).**

* Kameran hade flyttat sig några pixlar — siffrorna satt 20 px längre åt höger och rörde vid
  bildens överkant. Mätfönstren i `calibration.json` pekade då fel, och **ingen sida gick att
  läsa**. Det syns inte som ett fel: körningen letar vidare under hela fönstret.
* Under tiden sparades **varje bild i minnet** (utsnitt + JPEG, ~250 kB per bild). Efter 30
  minuter (`WINDOW_S`) hade ~300 MB samlats i en LXC med 512 MB → **OOM-killern dödade tjänsten
  mitt i körningen**, systemd startade om den var ~31:a minut, och samma sak hände igen. I
  loggen syntes bara `startar korning` — ingen `klar`-rad, inget värde, ingen förklaring.
* Körningen håller nu bara de **sista 200 bilderna** i minnet (`MAX_BUFFERED_FRAMES`). Det
  räcker: en sida står i 10–12 s, displayens varv är ~1 minut och värdet letas upp mot slutet
  av körningen. Minnet är begränsat till ~50 MB hur länge körningen än letar.
* Nytt test: en körning som aldrig hittar värdet får inte samla fler bilder än taket.
* `calibration.json` mättes om mot kamerans nya läge (cellrutorna flyttades +20 px i x och
  några px i y). Filen är platsspecifik och ligger inte i repot.
* Verifierat live efter fixen: värdet **1.34** (konfidens 0.91) och flödet läses som förut.

## 0.19.0 — 2026-09-26

**Kameran i Home Assistant visar bilden igen.**

* Entiteten `camera.vatten_kamera_senaste_bild` ("Last image") skapades men svarade aldrig med
  någon bild. Orsaken var klassordningen: `SenasteBildCamera` ärver `VattenKameraEntity`
  **före** HA:s `Camera`, och HA:s `BaseCoordinatorEntity.__init__` anropar **inte**
  `super().__init__()`. Då körs aldrig `Camera.__init__`, som sätter upp `_cache` och
  `access_tokens` — och HA:s cachade egenskaper (`is_on`, `is_streaming`, `entity_picture`)
  kastar då `AttributeError`, så ingen bild kan hämtas.
* Fixen är den som HA:s egna integrationer använder när de blandar `CoordinatorEntity` med
  `Camera`: `Camera.__init__(self)` anropas uttryckligen i `__init__`.
* Nytt test (`tests/test_hacs.py`) läser `camera.py` som ett syntaxträd och kräver att
  anropet finns kvar.

## 0.18.0 — 2026-09-26

**Läckagelarmet kräver ett oavbrutet uttag i 30 minuter (och kunde tidigare aldrig tändas).**

* Larmvillkoret krävde att den **äldsta** läsningen i 30-minutersfönstret var minst 24 minuter
  gammal. Tjänsten läser var tionde minut, så den äldsta läsningen i fönstret är som mest
  ~20 minuter — **larmet kunde alltså aldrig tändas**, och hade det tänts hade det slocknat
  vid nästa läsning. Mätt mot simulerad historik i tjänstens takt.
* Nu mäts längden som en **obruten följd av läsningar över tröskeln**, i *tid* i stället för i
  antal: 30 minuter är tre läsningar var tionde minut eller femton varannan. Larmet ligger
  kvar så länge det rinner och slocknar vid första läsningen med stilla vatten.
* **Ett badkar, en dusch eller en tvätt larmar inte** — det är korta uttag. Ett oavbrutet
  uttag i 30 minuter gör det.
* Två spärrar: ett glapp mellan läsningarna som är längre än kravet gör att följden inte
  bedöms alls (t.ex. efter ett avbrott), och en läsning **utan** känt flöde larmar aldrig.
* Tester: 201 (fyra nya för takten, badkaret, släckningen och glappet).

## 0.17.0 — 2026-09-26

**Flödet läses i samma körning som värdet — och ett läckagelarm.**

* Displayens varv är `klocka → spolttid 02:00 → VÄRDET → FLÖDET`. Värdet och flödet ser
  **likadana** ut för avläsaren; bara ordningen skiljer dem. Körningen läser därför värdet som
  förut och tar flödet på sidan efter, och stannar först när båda är fångade
  (`FLOW_EXTRA_S`, körningen tar ~20 sekunder längre).
* Nya inställningar: `READ_FLOW`, `FLOW_EXTRA_S`, `FLOW_WARN`, `FLOW_WARN_MINUTES`,
  `FLOW_UNIT`. Flödet hamnar i `latest.json`, i historiken, som streckad linje i grafen och i
  Home Assistant (`sensor.vatten_kamera_flode`, `binary_sensor.vatten_kamera_lackage`).
* Flödesenheten `l/h` är en **gissning** som ska kontrolleras mot pumpen.

## 0.16.0 — 2026-09-26

* Containern ärvde UTC medan Proxmox-hosten kör `Europe/Stockholm` → tiderna blev två timmar
  fel och en nattkörning hade startat fel. Tidszonen följer nu med från hosten
  (`--timezone` i installationsskripten).
* Länk som lägger till repot i HACS med ett klick (README).

## 0.15.0 — 2026-09-26

* **Tjänsten dör inte längre utan kalibrering.** Saknades `calibration.json` kastade
  `NightlyRunner.__init__` ett fel, hela processen (och därmed gränssnittet) dog och systemd
  startade om i evig loop — felet syntes bara i journalen. Nu blir kalibreringen `None`,
  körningen hoppas över, `/api/health` svarar `kalibrering: false`, gränssnittet visar vad som
  saknas och `reload()` plockar upp filen utan omstart.

## 0.14.2 — 2026-09-26

* Tomma värden följer inte med i inställningsfilen — annars kunde `--unit l` från
  installationen raderas av en tom rad.

## 0.14.1 — 2026-09-26

* Installationsskripten kontrollerar att filerna finns **innan** containern skapas: en
  felstavad sökväg lämnar inte en halvfärdig container efter sig.

## 0.14.0 — 2026-09-26

* Filerna kopieras med `pct push` i stället för `scp` (en ny container har ingen SSH-server).
* `proxmox-create.sh --settings`: containern får med sig `.env`, kalibreringen, läsprofilen och
  kamerabackupen i samma kommando.

## 0.13.0 — 2026-09-26

* **`tools/settings_file.py`**: flyttar hela intrimningen (`.env`, `calibration.json`,
  `camera_profile.json`, `camera_settings_backup.json`) till en annan maskin — **utan**
  lösenord och tokens (allt som slutar på `_PASSWORD`/`_TOKEN` filtreras bort).

## 0.12.3 — 2026-09-26

* Installationen: locale-varningarna tystade, rätt schema i utskriften (inget "Klockslag
  02:05" i intervall-läget), frågar efter kamerans användare och säger att den tar några
  minuter.

## 0.12.2 — 2026-09-26

* **Brand-ikonen** (`brand/icon.png`) med i git — annars saknas den när HACS installerar.
* README: guiden **"Lägga in kameran"**, kommandona inuti containern (`pct enter`,
  `install.sh`, drift), `curl` i en helt ny container, och vad repot måste uppfylla innan
  HACS kan använda det.
* **Repot gjordes publikt** (HACS kan inte läsa privata repon) och historiken skrevs om så att
  kamerans adress och kalibreringen är borta ur *all* historik.

## 0.12.1 — 2026-09-26

* Installationen i LXC: rätt sökväg för kalibreringen, kalibreringen kan följa med in, och ett
  dubbelt fält bort ur gränssnittet.

## 0.12.0 — 2026-09-21

* **Bara bevisbilden sparas** (en per läsning, ~110 kB) i stället för en bild per läsbar sida —
  från ~180 MB/dygn till ~16 MB/dygn. `tools/daily_report.py` ger en stabilitetsrapport.
* Ändrat läsintervall slår igenom **direkt**: nästa tid räknas om medan tjänsten väntar.
* **Kameran sköts i gränssnittet** (läget just nu, läsprofil, backup, återställ) och inga
  kamerauppgifter ligger i repot.

## 0.11.0 — 2026-09-21

* **Graf över värdet** där man klickar på en punkt och ser bevisbilden värdet lästes ur.
  Bilderna städas automatiskt och sparas i 7 dygn.

## 0.10.0 — 2026-09-21

* **Tre lägen**: `intervall` (hela tiden, standard), `manuell` (bara på begäran) och `natt`.
* **HACS-integrationen**: `sensor.vatten_kamera_niva`, `..._senast_last`, `..._status`,
  `binary_sensor..._lasning_ok`, `button..._las_nu` och `camera..._senaste_bild`. Ingen
  bildbehandling i HA och inga extra paket.

## 0.9.0 — 2026-09-21

* Värdet läses rätt: mätfönstren mättes om mot **riktiga bilder** i stället för ett idealt
  sjusegment (displayens fyra har stapeln ända upp, sexan/femman har en hake, översta strecket
  lutar ner i `f`). 80 av 80 siffror rätt med `tools/check_digits.py`.
* Röstdningen följer sidan efter `02:00`; en oläsbar sida på många bilder publicerar **inget**
  (flödessidan `0.00` ser likadan ut och får aldrig bli värdet).

## 0.7.0 — 2026-09-20

* **Kameran ser panelen snett** → varje sifferposition mäts för sig (x och y), inte alla på
  samma rad.
* **Exponeringen är kritisk** (röd LED är svag i blåkanalen): gain och slutare mäts med
  `main.py image tune`; kameran tippas så översta siffran inte klipps.
* Tiden som gäller är **pumpens** klocka — den går ~5 minuter efter, därför `RUN_AT`.
* Nian har ett **kort** bottenstreck och ettans stapel lyser i samma fönster → fönstren är
  avvägda mot den här displayens typsnitt, inte mot ett idealt sjusegment.

## 0.6.1 — 2026-09-18

* Mätfönstren tål glöden från smala ettor — värdet läses nu.

## 0.6.0 — 2026-09-18

* Varje bildruta riktas in mot en referensbild.

## 0.5.x — 2026-09-18

* 0.5.3: krav på **släckt första position** skiljer värdet från klockan och spolttiden.
* 0.5.2: jämn delning av sifferbandet och uppmätta sifferfönster.
* 0.5.1: mittensegmentet läses inte längre som tillslaget i en nolla.
* 0.5.0: fyra siffror i displayen, bredare ROI och bredare segmentfönster.

## 0.4.0 — 2026-09-18

* Siffrorna hittas som **klumpar** och displayen mäts med siffror i stället för ögonmått.
* **Kameran lånas bara under läsningen** och lämnas aldrig i det mörka läget (hände en gång —
  användaren såg en helt svart bild).
* Kamerans backup och läsprofil är lokal konfiguration, inte kod.

## 0.3.0 — 2026-09-18

* Värdeformatet är `d.dd`: två decimaler, `122` är alltså `1.22` — och alla siffror måste
  lysa för att värdet ska godkännas.

## 0.2.0 — 2026-09-18

* Utsnittet dras åt automatiskt och ett diagnoskommando (`main.py diagnose`) tillkom.
* Kalibreringen är platsspecifik och versionshanteras inte.

## 0.1.0 — 2026-09-18

* Första versionen: läser pumpdisplayen efter 02:00 och skickar värdet till Home Assistant.
