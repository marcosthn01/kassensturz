"""Turn raw counterparty strings into a clean merchant name, a stable key and a category guess.

Bank statements spell the same shop in many ways ("REWE SAGT DANKE 1234//MUENCHEN/DE",
"Rewe Markt GmbH"). The brand table maps the common German ones to one name and category;
everything else is cleaned of payment processor prefixes, legal forms and location suffixes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from .text import alnum_key, fold, squash, strip_bidi


@dataclass(frozen=True)
class Merchant:
    name: str
    key: str
    category: Optional[str] = None  # taxonomy key guessed from the brand table
    via: Optional[str] = None  # payment processor in between, e.g. "PayPal"


# Brand table: (regex on folded text, display name, category key). First match wins, so more
# specific entries come before general ones (Amazon Prime before Amazon, Uber Eats before Uber).
_BRANDS_RAW: list[tuple[str, str, str]] = [
    # --- streaming and digital subscriptions
    (r"netflix", "Netflix", "abos"),
    (r"spotify", "Spotify", "abos"),
    (r"disney\s*(\+|plus)|disneyplus", "Disney+", "abos"),
    (r"prime video|primevideo|amazon prime|amzn prime|prime membership|amazon digital|amznprime", "Amazon Prime", "abos"),
    (r"audible", "Audible", "abos"),
    (r"kindle", "Kindle", "medien"),
    (r"apple\.com/bill|itunes|apple services|icloud|apple music|apple tv", "Apple Dienste", "abos"),
    (r"youtube", "YouTube", "abos"),
    (r"google one|google storage|google cloud|google workspace|google play|google payment|^google\b", "Google", "abos"),
    (r"\bdazn\b", "DAZN", "abos"),
    (r"\bsky (deutschland|de|tv|ticket)|^sky\b|\bwow tv\b", "Sky", "abos"),
    (r"rtl\s*\+|rtlplus|tvnow", "RTL+", "abos"),
    (r"\bjoyn\b", "Joyn", "abos"),
    (r"paramount\s*(\+|plus)", "Paramount+", "abos"),
    (r"\bdeezer\b", "Deezer", "abos"),
    (r"\btidal\b", "Tidal", "abos"),
    (r"crunchyroll", "Crunchyroll", "abos"),
    (r"zattoo", "Zattoo", "abos"),
    (r"waipu", "waipu.tv", "abos"),
    (r"playstation|sony interactive|\bpsn\b", "PlayStation", "abos"),
    (r"xbox|msft \*|microsoft\s*\*|microsoft 365|\bmsbill\b|^microsoft\b", "Microsoft", "abos"),
    (r"nintendo", "Nintendo", "hobby"),
    (r"steamgames|steam purchase|^steam\b|valve corp", "Steam", "hobby"),
    (r"epic games", "Epic Games", "hobby"),
    (r"twitch", "Twitch", "abos"),
    (r"patreon", "Patreon", "abos"),
    (r"openai|chatgpt", "OpenAI", "abos"),
    (r"anthropic|claude\.ai", "Anthropic", "abos"),
    (r"\bgithub\b", "GitHub", "abos"),
    (r"\bnotion\b", "Notion", "abos"),
    (r"dropbox", "Dropbox", "abos"),
    (r"\badobe\b", "Adobe", "abos"),
    (r"\bcanva\b", "Canva", "abos"),
    (r"1password", "1Password", "abos"),
    (r"nordvpn|expressvpn|surfshark|proton (vpn|mail|ag)", "VPN-Dienst", "abos"),
    (r"duolingo", "Duolingo", "weiterbildung"),
    (r"\bbabbel\b", "Babbel", "weiterbildung"),
    (r"headspace|\bcalm\.com|\bcalm\b", "Meditations-App", "abos"),
    (r"\bstrava\b", "Strava", "sport"),
    (r"\bkomoot\b", "komoot", "sport"),
    (r"blinkist", "Blinkist", "medien"),
    (r"zeit verlag|zeit online|\bdie zeit\b", "DIE ZEIT", "medien"),
    (r"spiegel(-| )verlag|spiegel\s*(plus|\+)|der spiegel", "DER SPIEGEL", "medien"),
    (r"sueddeutsche|sz plus|sz-plus|\bsz digital", "Süddeutsche Zeitung", "medien"),
    (r"frankfurter allgemeine|\bfaz\b", "F.A.Z.", "medien"),
    (r"handelsblatt", "Handelsblatt", "medien"),
    # --- food delivery before ride hailing
    (r"uber\s*\*?\s*eats|ubereats", "Uber Eats", "lieferdienst"),
    (r"lieferando|takeaway\.com|just eat", "Lieferando", "lieferdienst"),
    (r"\bwolt\b", "Wolt", "lieferdienst"),
    (r"deliveroo", "Deliveroo", "lieferdienst"),
    (r"domino'?s", "Domino's", "lieferdienst"),
    (r"foodora", "foodora", "lieferdienst"),
    (r"pizza\.de", "pizza.de", "lieferdienst"),
    (r"hellofresh", "HelloFresh", "supermarkt"),
    (r"flaschenpost", "flaschenpost", "supermarkt"),
    (r"\bflink\b", "Flink", "supermarkt"),
    (r"\bgorillas\b", "Gorillas", "supermarkt"),
    (r"\bpicnic\b", "Picnic", "supermarkt"),
    (r"knuspr", "Knuspr", "supermarkt"),
    # --- supermarkets
    (r"\brewe\b", "REWE", "supermarkt"),
    (r"\bedeka\b|\be[- ]?center\b|\be aktiv markt|nah (und|&) gut|marktkauf", "EDEKA", "supermarkt"),
    (r"\blidl\b", "Lidl", "supermarkt"),
    (r"\baldi\b", "ALDI", "supermarkt"),
    (r"\bnetto (marken|app|apd|deutschland|filiale|sagt)|^netto\b|netto[- ]discount", "Netto", "supermarkt"),
    (r"\bpenny\b", "PENNY", "supermarkt"),
    (r"kaufland", "Kaufland", "supermarkt"),
    (r"\bnorma\b", "NORMA", "supermarkt"),
    (r"\btegut\b", "tegut", "supermarkt"),
    (r"\bglobus (sb|handelshof|markthalle|warenhaus)|^globus\b", "Globus", "supermarkt"),
    (r"\bfamila\b", "famila", "supermarkt"),
    (r"denn'?s bio|dennree|denns", "Denns BioMarkt", "supermarkt"),
    (r"alnatura", "Alnatura", "supermarkt"),
    (r"bio company", "Bio Company", "supermarkt"),
    (r"basic (ag|bio)|vollcorner|biomarkt|bioladen|reformhaus", "Biomarkt", "supermarkt"),
    (r"nahkauf", "nahkauf", "supermarkt"),
    (r"v[- ]markt\b|feneberg|\bwasgau\b|\bcombi\b|hit[- ]markt|\bhit (verbrauchermarkt|handelsgruppe)", "Supermarkt", "supermarkt"),
    (r"getraenke\s*(hoffmann|markt|quelle|land|welt)|\borterer\b|trinkgut|\bfristo\b|getraenkemarkt", "Getränkemarkt", "supermarkt"),
    (r"wochenmarkt|metzgerei|fleischerei|feinkost|obst (und|&) gemuese|asia (markt|shop)|supermarkt|lebensmittel", "Lebensmittelgeschäft", "supermarkt"),
    # --- drugstores
    (r"\bdm[\s-]*(drogerie|drogeriemarkt|markt)|\bdm fil|^dm\b|\bdm\.de\b", "dm", "drogerie"),
    (r"rossmann", "Rossmann", "drogerie"),
    (r"drogerie\s*mueller|mueller\s*(drogerie|handels|grosshandels|sagt)", "Müller", "drogerie"),
    (r"\bbudni", "Budni", "drogerie"),
    # --- bakeries and cafés
    (r"starbucks", "Starbucks", "cafe"),
    (r"backwerk|\bkamps\b|\bditsch\b|le crobag|back[- ]factory|rischart|hoeflinger|zoettl|\bihle\b|wimmer baeck|hofpfisterei|\bjunge die baeck|\bsteinecke\b|\bwiener feinbaeck|\bcoffee fellows|einstein kaffee|dunkin|tchibo coffee|balzac", "Bäckerei", "cafe"),
    (r"baeckerei|baecker\b|backstube|backhaus|konditorei|\bcafe\b|kaffeehaus|kaffeeroest|coffee|espresso|eisdiele|eiscafe|gelateria|eismanufaktur", "Café & Bäcker", "cafe"),
    # --- restaurants
    (r"mcdonald", "McDonald's", "restaurant"),
    (r"burger king", "Burger King", "restaurant"),
    (r"\bkfc\b|kentucky fried", "KFC", "restaurant"),
    (r"\bsubway\b", "Subway", "restaurant"),
    (r"vapiano", "Vapiano", "restaurant"),
    (r"l'?\s*osteria", "L'Osteria", "restaurant"),
    (r"hans im glueck", "Hans im Glück", "restaurant"),
    (r"\bnordsee\b", "NORDSEE", "restaurant"),
    (r"dean\s*(&|and|und)\s*david", "dean&david", "restaurant"),
    (r"five guys", "Five Guys", "restaurant"),
    (r"pizza hut", "Pizza Hut", "restaurant"),
    (r"peter pane|sausalitos|\bblock house|\bmaredo\b|\bcoa\b|\bmoschmosch|\bnotsobad|\bhaferkater|\byorma", "Restaurant", "restaurant"),
    (r"restaurant|ristorante|trattoria|pizzeria|osteria|gasthaus|gasthof|gaststaette|wirtshaus|brauhaus|braeustueberl|biergarten|augustiner|paulaner|hofbraeu|loewenbraeu|sushi|ramen|doener|kebap|kebab|imbiss|bistro|\bburgers?\b|burgerme|steakhouse|tapas|cantina|taverna|taverne|\bmensa\b|kantine|\bgrill\b|\bthai\b|curry|falafel|\bpizza\b|\bpasta\b|speisewirtschaft|\bwok\b", "Restaurant", "restaurant"),
    (r"\bbar\b(?!-)|\bpub\b|cocktail|kneipe|weinbar|shisha|nightclub|\bdisco|\bbiergaertchen", "Bar", "bar"),
    # --- public transport
    (r"deutschland-?ticket|\bd-ticket\b|deutschlandticket", "Deutschlandticket", "oepnv"),
    (r"\bmvg\b|muenchner verkehrsgesellschaft", "MVG", "oepnv"),
    (r"\bbvg\b|berliner verkehrsbetriebe", "BVG", "oepnv"),
    (r"\bhvv\b|hamburger verkehrsverbund", "HVV", "oepnv"),
    (r"\bmvg\b|\bmvv\b|\bbvg\b|\bhvv\b|\bvbb\b|\brmv\b|\bvrr\b|\bkvb\b|\bvgn\b|\bvvs\b|\bvrs\b|\bswb bus|rheinbahn|\bs-bahn\b|verkehrsbetrieb|verkehrsverbund|verkehrsgesellschaft|stadtwerke.*verkehr|handyticket|nahverkehr", "ÖPNV", "oepnv"),
    (r"swapfiets", "Swapfiets", "oepnv"),
    # --- long distance
    (r"db vertrieb|db fernverkehr|deutsche bahn|\bbahn\.de\b|db bahn|\bdb regio|db reise|bahncard|\bdb (ag|navigator|automat|bordgastronomie|station)\b", "Deutsche Bahn", "fernverkehr"),
    (r"flixbus|flixtrain|flix se|flixmobility|^flix\b", "FlixBus", "fernverkehr"),
    (r"\boebb\b|\bsbb\b|trainline|eurostar|thalys|westbahn|italo treno|trenitalia|\bsncf\b|omio", "Bahnticket", "fernverkehr"),
    # --- fuel
    (r"\baral\b", "Aral", "tanken"),
    (r"\bshell\b", "Shell", "tanken"),
    (r"\besso\b", "Esso", "tanken"),
    (r"totalenergies|\btotal (station|tankstelle|deutschland)|^total\b", "TotalEnergies", "tanken"),
    (r"\bjet (tankstelle|station|ts)|^jet\b|\bavia\b|\bagip\b|\beni (station|deutschland)|\bomv\b|\bhem (tankstelle|station)|^hem\b|star tankstelle|\borlen\b|\bbft\b|allguth|westfalen (tankstelle|ag)|tankstelle|tankcenter|\btank\s*&\s*rast|raiffeisen.*tank|\bclassic tank|sprint tank|\bfreie tank", "Tankstelle", "tanken"),
    (r"ionity|enbw mobility|tesla supercharg|ladestation|ladesaeule|chargepoint|\bshell recharge|ewe go|maingau.*autostrom", "Ladestrom", "tanken"),
    # --- car
    (r"\badac\b", "ADAC", "auto"),
    (r"\ba\.?t\.?u\b|\btuev\b|\bdekra\b|kfz[- ]|werkstatt|autohaus|reifen|waschanlage|waschstrasse|waschpark|mr\.? wash|carglass|autoteile|zulassungsstelle|kfz-zulassung|pitstop|\bvergoelst|fahrschule", "Auto & Werkstatt", "auto"),
    (r"parkhaus|parkgarage|tiefgarage|\bparken\b|\bapcoa\b|contipark|q-park|easypark|parkster|park\s*now|paybyphone|parkraum|parkplatz|\bp\+r\b", "Parken", "auto"),
    (r"toll collect|asfinag|vignette|\bmaut\b|autostrade|telepass", "Maut", "auto"),
    # --- taxi and sharing
    (r"^uber\b|\buber\s*\*|uber bv|uber trip|help\.uber", "Uber", "sharing"),
    (r"\bbolt\.eu|^bolt\b|bolt operations", "Bolt", "sharing"),
    (r"free\s*now|freenow|mytaxi", "FREE NOW", "sharing"),
    (r"\btaxi\b|taxizentrale|isarfunk", "Taxi", "sharing"),
    (r"\btier (de|mobility|scooter)|^tier\b|\blime\b|lime\*|\bvoi (scooter|tech)|^voi\b|\bdott\b|bird rides", "E-Scooter", "sharing"),
    (r"share\s*now|sharenow|sixt share|miles mobility|^miles\b(?! (&|and|und) more)|\bflinkster|stattauto|\bcambio\b|\bemmy\b|nextbike|call a bike|mvg rad|\bdonkey republic|blablacar|\bfree2move", "Sharing", "sharing"),
    (r"\bsixt\b|europcar|\bhertz\b|\bavis\b|enterprise rent|buchbinder|starcar|mietwagen|autovermietung|rent[- ]a[- ]car", "Mietwagen", "sharing"),
    # --- flights
    (r"lufthansa|eurowings|ryanair|easyjet|wizz air|wizzair|\bcondor\b|tuifly|\bklm\b|air france|british airways|\bswiss (international|air)|austrian airlines|turkish airlines|emirates|qatar airways|\bvueling|\biberia\b|\btap (air|portugal)|aegean|norwegian air|\bsas (scandinavian|airlines)|united airlines|delta air|american airlines|air canada|\betihad|pegasus air|sunexpress|kiwi\.com|opodo|fluege\.de|flugladen|skyscanner", "Flug", "flug"),
    (r"flughafen|airport", "Flughafen", "urlaub"),
    # --- lodging and travel
    (r"booking\.com|\bbooking bv|hotel at booking", "Booking.com", "unterkunft"),
    (r"airbnb", "Airbnb", "unterkunft"),
    (r"motel one|\bibis\b|nh hotel|marriott|\bhilton\b|\baccor\b|a&o host|a und o host|meininger|premier inn|b&b hotel|\bhrs\b|hotels\.com|expedia|\bhotel\b|hostel|pension\b|ferienwohnung|ferienhaus|fewo|jugendherberge|campingplatz|\bcamping\b|\bresort\b|gaestehaus", "Unterkunft", "unterkunft"),
    (r"\btui\b|getyourguide|holidaycheck|reisebuero|check24 reise|urlaubsguru|ab-in-den-urlaub|weg\.de|bergbahn|seilbahn|skipass|liftgesell|kurtaxe|tourist", "Urlaub", "urlaub"),
    # --- clothing
    (r"h\s*&\s*m\b|h & m|hennes|\bh\+m\b|^hm\b|hm\.com", "H&M", "kleidung"),
    (r"\bzara\b", "Zara", "kleidung"),
    (r"(?<![a-z])c\s*&\s*a\b|c\+a mode|\bc und a\b", "C&A", "kleidung"),
    (r"zalando", "Zalando", "kleidung"),
    (r"about\s*you", "ABOUT YOU", "kleidung"),
    (r"\basos\b|uniqlo|primark|peek\s*(&|und)\s*cloppenburg|\bp&c\b|\bnike\b|adidas|\bpuma\b|deichmann|\bsnipes\b|foot\s*locker|tk\s*maxx|esprit|s\.\s?oliver|jack\s*&\s*jones|vero moda|\bmango\b|bershka|pull\s*&\s*bear|breuninger|\bvinted\b|new yorker|hunkemoeller|intimissimi|calzedonia|bestsecret|ludwig beck|\bhirmer\b|lodenfrey|\bkonen\b|engelhorn|\bshein\b|tommy hilfiger|levi'?s|\bcos\b store|\bweekday\b|\bmonki\b|& other stories|massimo dutti|\bgoertz\b|\bgap\b|marc o'?polo|\bboss (store|shop)|hugo boss|\bsnocks\b|armedangels|\bworkwear|schuhhaus|\bschuhe\b|\bmode\b|modehaus|bekleidung|outfitter|\btextil", "Kleidung", "kleidung"),
    # --- electronics
    (r"media\s*markt|mediamarkt", "MediaMarkt", "elektronik"),
    (r"\bsaturn\b", "Saturn", "elektronik"),
    (r"apple store|apple retail|apple distribution|^apple\b", "Apple", "elektronik"),
    (r"conrad electronic|conrad\.de|cyberport|notebooksbilliger|\balternate\b|mindfactory|\bgravis\b|\bexpert\b|euronics|reichelt|caseking|\bcoolblue\b|\bgalaxus\b|medimax|\bteufel\b|\bsamsung\b|back market|backmarket|refurbed|\brebuy\b", "Elektronik", "elektronik"),
    # --- online marketplaces
    (r"amazon|amzn|\bamz\*", "Amazon", "online"),
    (r"\bebay\b", "eBay", "online"),
    (r"kleinanzeigen", "Kleinanzeigen", "online"),
    (r"otto\.de|otto gmbh|otto payments|otto \(gmbh|otto versand|^otto$", "OTTO", "online"),
    (r"aliexpress|alibaba|\btemu\b|\bwish\.com|\betsy\b|\bjoom\b", "Online-Marktplatz", "online"),
    (r"galeria|karstadt|kaufhof|\bwoolworth|\btedi\b|\baction (deutschland|filiale|\d)|^action\b|nanu[- ]nana|\beuroshop|\bkik\b|maec geiz|mac geiz|\bthomas philipps", "Kaufhaus", "online"),
    # --- furniture and DIY
    (r"\bikea\b", "IKEA", "einrichtung"),
    (r"\bobi\b|bauhaus|hornbach|\btoom\b|hagebau|globus baumarkt|baumarkt|\bbaywa\b|raiffeisen[- ]markt|eisenwaren|\bwuerth\b", "Baumarkt", "einrichtung"),
    (r"xxxlutz|xxxl|hoeffner|\bpoco\b|\broller\b|segmueller|\bjysk\b|daenisches bettenlager|butlers|westwing|home24|wayfair|moemax|\bkare\b|moebel|einrichtung|\bbett1|emma matratze|zurbrueggen|\bporta moebel|\bconnox|\bmade\.com|\bmanufactum|\bwmf\b|\bzwilling\b|villeroy", "Möbel & Einrichtung", "einrichtung"),
    (r"dehner|pflanzen[- ]koelle|gartencenter|gaertnerei|\bfloristik", "Gartencenter", "einrichtung"),
    # --- sport
    (r"mcfit|rsg group|\bfitx\b|fitness first|john reed|clever\s*fit|urban sports|urbansportsclub|body \+ soul|body and soul|\bkieser\b|fitnessstudio|\bfitness\b|\begym\b|wellpass|\bgym\b|crossfit|eversports|classpass", "Fitnessstudio", "sport"),
    (r"decathlon|sportscheck|intersport|bergzeit|globetrotter|bike24|\brose bikes|fahrrad|radsport|zweirad stadler|sport (schuster|conrad|2000)|bergfreunde|sportgeschaeft", "Sportgeschäft", "sport"),
    (r"sportverein|turnverein|\btsv\b|\bsv \d|\bsc \d|schwimmbad|hallenbad|freibad|\bbaeder\b|boulder|kletter|\byoga\b|pilates|\bgolf\b|tennis|alpenverein|\bdav\b|\bsoccer|\bsquash\b|tanzschule|kampfsport|reitverein|eislauf|skigebiet", "Sport", "sport"),
    # --- culture and events
    (r"eventim|ticketmaster|eventbrite|reservix|muenchen\s*ticket|\bticket\.io|\bdice\.fm|resident advisor", "Tickets", "kultur"),
    (r"\bkino\b|cinema|cinemaxx|cinestar|\buci (kinowelt|kino)|mathaeser|cineplex|filmtheater|lichtspiel|\bastor\b film", "Kino", "kultur"),
    (r"theater|kammerspiele|schauspielhaus|\boper\b|staatsoper|museum|pinakothek|konzert|philharmonie|\bzoo\b|tierpark|hellabrunn|\btherme\b|freizeitpark|europa-?park|legoland|phantasialand|planetarium|ausstellung|galerie\b|schloss\b|schloesserverwaltung|\bfestival\b|volksfest|oktoberfest|escape room|bowling|minigolf|lasertag|kart(bahn|center)|trampolin", "Kultur & Ausflug", "kultur"),
    # --- hobby, books
    (r"thalia|hugendubel|osiander|buecher\.de|medimops|\bmomox\b|buchhandlung|\bbuch\b|tolino|bookbeat|storytel", "Bücher", "medien"),
    (r"\blego\b|spielwaren|gamestop|bastel|idee\.? creativ|musikhaus|thomann|music store|\bfoto\b|calumet|angelsport|modellbau|\bsmyths\b|toys", "Hobby", "hobby"),
    # --- health
    (r"apotheke|docmorris|shop[- ]apotheke|redcare|medpex|aponeo|pharmacy|farmacia|pharmacie", "Apotheke", "apotheke"),
    (r"fielmann|apollo[- ]optik|mister spex|\boptik\b|optiker|hoergeraete|\bgeers\b|\bkind hoer", "Optiker", "arzt"),
    (r"zahnarzt|zahnaerzt|kieferortho|dr\. ?med|\bpraxis\b|facharzt|hausarzt|\baerzt|\barzt\b|klinik|krankenhaus|physio|orthopaed|radiolog|labor (dr|augsburg|muenchen)|augenarzt|hautarzt|heilpraktik|osteopath|psychotherap|\bpvs\b|verrechnungsstelle|abrechnungsstelle|logopaed|ergotherap|sanitaetshaus|medizin", "Arzt & Behandlung", "arzt"),
    (r"friseur|frisoer|barber|coiffeur|\bhair\b|haarstudio|kosmetik|nagelstudio|\bnails\b|massage|\bspa\b|douglas|sephora|flaconi|\brituals\b|\blush\b|body shop|parfuemerie|waxing|tattoo|piercing", "Friseur & Pflege", "pflege"),
    # --- health insurance (statutory funds) before generic insurers
    (r"techniker krankenkasse|\btk[- ]|\baok\b|\bbarmer\b|\bdak\b|\bikk\b|\bbkk\b|\bkkh\b|\bhkk\b|knappschaft|krankenkasse|krankenversicherung|\bdkv\b|hallesche|\bsbk\b|mobil krankenkasse|debeka kranken|pflegeversicherung|envivas|zahnzusatz", "Krankenversicherung", "krankenversicherung"),
    (r"berufsunfaehigkeit|lebensversicherung|rentenversicherung ag|alte leipziger|swiss life|canada life|lv 1871|riester|ruerup|basisrente|altersvorsorge|unfallversicherung|risikoleben|sterbegeld|\bbu[- ]versicherung", "Vorsorge", "vorsorge"),
    (r"allianz|\baxa\b|\bhuk\b|huk-?coburg|huk24|\bergo\b|generali|debeka|signal iduna|r\+v|\bruv\b|zurich (insurance|versicherung|gruppe)|\bhdi\b|gothaer|\bdevk\b|\blvm\b|wuerttembergische|\bwwk\b|barmenia|hanse\s?merkur|cosmos\s?direkt|getsafe|\bfriday (versicherung|insurance)|\bclark\b|wefox|nuernberger versicherung|continentale|\barag\b|advocard|roland rechtsschutz|adam riese|interrisk|\bvhv\b|die bayerische|versicherungskammer|\bvkb\b|provinzial|helvetia|\bbasler\b|ammerlaender|haftpflichtkasse|\bneodigital|\bluko\b|\blemonade\b|versicherung|haftpflicht|hausrat|rechtsschutz|assekuranz", "Versicherung", "sachversicherung"),
    # --- utilities
    (r"vattenfall|\be\.?on (energie|deutschland)|^eon\b|^e\.on\b|\benbw\b|\brwe\b|eprimo|yello strom|lichtblick|naturstrom|green planet energy|greenpeace energy|\btibber\b|octopus energy|\bostrom\b|\bentega\b|mainova|n-ergie|\bewe (vertrieb|ag)|lekker energie|maingau energie|montana (energie|group)|polarstern|stromio|gruenwelt|\bextraenergie|energieversorg|stadtwerke|\bswm\b|sw muenchen|fernwaerme|erdgas|\bstrom\b|gasversorg|\benergie\b", "Strom & Gas", "strom_gas"),
    # --- telecom
    (r"congstar", "congstar", "internet_telefon"),
    (r"telekom|t-mobile|magenta", "Telekom", "internet_telefon"),
    (r"vodafone|unitymedia|kabel deutschland", "Vodafone", "internet_telefon"),
    (r"\bo2\b|telefonica|\bblau\.de|\bayyildiz", "O2", "internet_telefon"),
    (r"1\s?&\s?1|1und1|drillisch|winsim|simplytel|sim\.de|premiumsim|handyvertrag\.de|smartmobil", "1&1", "internet_telefon"),
    (r"aldi\s?talk|lidl connect|fraenk|freenet|klarmobil|mobilcom|\bpyur\b|tele columbus|m-net|\bmnet\b|netcologne|ewe tel|\bhtp\b|\botelo\b|lebara|lycamobile|starlink|\bhigh mobile|\bsimon mobile|\bfonic\b|tchibo mobil|edeka smart|deutsche glasfaser|\bglasfaser|mobilfunk|\bdsl\b", "Internet & Mobilfunk", "internet_telefon"),
    (r"rundfunk|beitragsservice|ard zdf", "Rundfunkbeitrag", "rundfunk"),
    # --- housing
    (r"vonovia|deutsche wohnen|\bgewofag|\bgwg\b|muenchner wohnen|dawonia|wohnungsbau|wohnbau|wohnungsgenossenschaft|baugenossenschaft|hausverwaltung|immobilienverwaltung|wohnungsverwaltung|grundstuecksverwaltung", "Vermieter", "miete"),
    (r"abfallwirtschaft|muellgebuehr|\bawm\b|stadtentwaesserung|wasserwerk|wasserversorg|abwasser|schornsteinfeger|kaminkehrer|\bista\b|\btechem\b|\bbrunata", "Nebenkosten", "nebenkosten"),
    # --- finance
    (r"trade republic", "Trade Republic", "sparen"),
    (r"scalable|baader bank|flatex|degiro|smartbroker|consorsbank|comdirect|bitpanda|coinbase|kraken|binance|\bbison\b|raisin|weltsparen|bausparkasse|bausparvertrag|schwaebisch hall|wuestenrot|\blbs\b|union investment|\bdws\b|deka(bank| investment)|fondsdepot|\betf\b|wertpapier|sparplan|\bdepot\b|vermoegenswirksam|growney|quirion|justetf|\bfinvesto|ebase", "Depot & Sparen", "sparen"),
    (r"finanzamt|steuerverwaltung|bundeskasse|hauptzollamt|kfz-?steuer|hundesteuer|grundsteuer|steuerberater|lohnsteuerhilfe|\bwiso\b|taxfix|smartsteuer", "Steuern", "steuern"),
    (r"darlehen|kreditrate|ratenkredit|\bleasing\b|santander consumer|targobank|easycredit|\bkfw\b|bundesverwaltungsamt|auxmoney|smava|kreditbank|consors finanz|creditplus|bank11|\bbdk\b|finanzierung|\bratenzahlung", "Kredit", "kredit"),
    # --- education
    (r"volkshochschule|\bvhs\b|udemy|coursera|skillshare|linkedin|masterclass|studierendenwerk|studentenwerk|semesterbeitrag|universitaet|hochschule|fernuni|nachhilfe|\bihk\b|goethe-?institut|sprachschule|sprachkurs|\bschule\b|pruefungsgebuehr|\bseminar\b|weiterbildung|\bkurs\b", "Bildung", "weiterbildung"),
    # --- family and pets
    (r"\bkita\b|kindergarten|kinderkrippe|kinderbetreuung|\bhort\b|babysitter|elternbeitrag|tagesmutter|jako-?o|ernsting'?s|babymarkt|baby\s?walz|windeln|spielzeug|\bkinder", "Kinder", "kinder"),
    (r"fressnapf|zooplus|futterhaus|tierarzt|tierklinik|kleintierpraxis|tieraerzt|hundeschule|\btasso\b|tierbedarf|zoo (& co|und co)|\bkoelle zoo|tierheim|hundesalon", "Haustier", "haustier"),
    # --- donations and gifts
    (r"\bspende|unicef|aerzte ohne grenzen|\bwwf\b|greenpeace|amnesty|caritas|diakonie|rotes kreuz|\bdrk\b|unhcr|sos-?kinderdorf|betterplace|gofundme|wikimedia|\btafel\b|misereor|brot fuer die welt|welthungerhilfe|plan international|world vision|\bnabu\b|bund naturschutz|kirchgeld|\bsea-?watch|\boxfam|malteser|johanniter", "Spende", "spende"),
    (r"fleurop|blume\s?2000|blumen|floris|geschenk|\bmydays|jochen schweizer|wunschgutschein|gutschein", "Geschenk", "geschenk"),
]

_BRANDS = [(re.compile(pattern), name, category) for pattern, name, category in _BRANDS_RAW]

# Payment processors that stand between the buyer and the real merchant.
_PROCESSORS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^paypal\b|^pp\b|paypal\s*\(?europe"), "PayPal"),
    (re.compile(r"^klarna\b"), "Klarna"),
    (re.compile(r"^sumup\b|^sum up\b"), "SumUp"),
    (re.compile(r"^zettle|^izettle|^iz\b"), "Zettle"),
    (re.compile(r"^sq\b|^square\b"), "Square"),
    (re.compile(r"^lsp\b|^lightspeed"), "Lightspeed"),
    (re.compile(r"^adyen\b"), "Adyen"),
    (re.compile(r"^stripe\b"), "Stripe"),
    (re.compile(r"^mollie\b"), "Mollie"),
    (re.compile(r"^(first data|payone|unzer|concardis|nexi|worldline|evo payments|elavon|telecash|computop|heidelpay|ratepay|payu|vr payment|micropayment|novalnet|billpay|riverty|afterpay|paydirekt|giropay)\b"), "Zahlungsdienst"),
]

_GENERIC_INNER = re.compile(r"^(paypal|zahlung|einkauf|payment|ueberweisung|rueckzahlung)( (zahlung|payment|einkauf))?\W*$")
_STAR_PREFIX = re.compile(r"^\s*([A-Za-z][\w .]{1,12}?)\s*[*_]{1,2}\s*(.+)$")
_PAYPAL_PURPOSE = [
    re.compile(r"Ihr Einkauf bei\s+(.+?)(?:\s*,|\s+AWV|\s+End-to-End|\s+EREF|$)", re.IGNORECASE),
    re.compile(r"PP\.\d+\.PP\s*\.?\s*(.+?)(?:\s*,|\s+Ihr Einkauf|$)", re.IGNORECASE),
]

_LEGAL_FORMS = re.compile(
    r"(?i)[,\s]+(?:gmbh\s*[&+]\s*co\.?\s*(?:kg|ohg|kgaa)|ag\s*&\s*co\.?\s*(?:kg|ohg|kgaa)|ggmbh|gmbh|mbh"
    r"|aktiengesellschaft|ag|se|kg|ohg|e\.\s?v\.?|eg|ug\s*\(haftungsbeschr(?:ae|ä)nkt\)|ug"
    r"|ltd\.?|limited|inc\.?|llc|s\.a\.r\.l\.?|s\.à r\.l\.?|sarl|s\.a\.?|b\.v\.?|bv|n\.v\.?|nv|s\.c\.a\.?|et cie|ab|plc"
    r"|e\.\s?k\.?|gbr|kgaa|a\.\s?g\.?|vvag|&\s*co\.?|co\.|international|deutschland|germany|europe|payments?|services?)$"
)
_THANKS = re.compile(r"(?i)\s+(sagt danke|dankt|bedankt sich|sagt danke!).*$")
_TRAILING_REF = re.compile(r"\s*[*#]+\s*[\w-]{4,}$")
_TRAILING_COUNTRY = re.compile(r"\s+(DE|DEU|GER|NL|NLD|LU|LUX|IE|IRL|GB|GBR|US|USA|FR|FRA|AT|AUT|CH|CHE|IT|ITA|ES|ESP|SE|DK|BE|PL)$")
_STORE_NUMBER = re.compile(r"\s+(fil\.?|filiale|nr\.?|#)?\s*\d{3,}\b.*$", re.IGNORECASE)
_GENERIC_NAMES = re.compile(r"^(visa|mastercard|girocard|kartenzahlung|lastschrift|ueberweisung|gutschrift|ec|debit|card)?$")


def _match_brand(folded: str) -> Optional[tuple[str, str]]:
    for pattern, name, category in _BRANDS:
        if pattern.search(folded):
            return name, category
    return None


_SMALL_WORDS = {"am", "im", "an", "in", "der", "die", "das", "und", "von", "vom", "zum", "zur", "bei", "auf", "fuer", "für", "mit", "de", "la", "le", "du", "da", "di", "e", "et", "y", "of", "the", "and"}
_GENERIC_LABELS = {
    "Supermarkt", "Getränkemarkt", "Lebensmittelgeschäft", "Biomarkt", "Bäckerei", "Café & Bäcker", "Restaurant",
    "Bar", "ÖPNV", "Bahnticket", "Tankstelle", "Ladestrom", "Auto & Werkstatt", "Parken", "Maut", "Taxi",
    "E-Scooter", "Sharing", "Mietwagen", "Flug", "Flughafen", "Unterkunft", "Urlaub", "Kleidung", "Elektronik",
    "Online-Marktplatz", "Kaufhaus", "Baumarkt", "Möbel & Einrichtung", "Gartencenter", "Fitnessstudio",
    "Sportgeschäft", "Sport", "Tickets", "Kino", "Kultur & Ausflug", "Bücher", "Hobby", "Apotheke", "Optiker",
    "Arzt & Behandlung", "Friseur & Pflege", "Krankenversicherung", "Vorsorge", "Versicherung", "Strom & Gas",
    "Internet & Mobilfunk", "Vermieter", "Nebenkosten", "Depot & Sparen", "Steuern", "Kredit", "Bildung",
    "Kinder", "Haustier", "Spende", "Geschenk", "VPN-Dienst", "Meditations-App",
}


def _capitalize(text: str) -> str:
    """Give all-caps or all-lowercase statement text a readable casing."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return text
    if not (all(ch.isupper() for ch in letters) or all(ch.islower() for ch in letters)):
        return text
    words = []
    for index, word in enumerate(text.split(" ")):
        core = re.sub(r"[^\w]", "", word).lower()
        if index > 0 and core in _SMALL_WORDS:
            words.append(word.lower())
        elif len(core) <= 3 and not re.search(r"[aeiouäöüy]", core) and word.isupper():
            words.append(word)  # likely an acronym: DB, KFC, BVG
        else:
            words.append("-".join(part[:1].upper() + part[1:].lower() for part in word.split("-")))
    return " ".join(words)


def clean_name(raw: str) -> str:
    """Strip location, reference numbers and legal forms from a counterparty name."""
    text = squash(raw)
    text = re.sub(r"\s*//.*$", "", text)
    text = re.sub(r"/[A-Z]{2}$", "", text)
    text = _THANKS.sub("", text)
    text = _TRAILING_REF.sub("", text)
    text = _TRAILING_COUNTRY.sub("", text)
    text = _STORE_NUMBER.sub("", text)
    previous = None
    while previous != text:
        previous = text
        text = _LEGAL_FORMS.sub("", text).rstrip(" .,-/*&+")
    text = squash(text.strip(" .,-/*&+"))
    return _capitalize(text)[:60]


def _inner_merchant(name: str, purpose: str, processor: str) -> Optional[str]:
    """The real merchant behind a payment processor, if the texts reveal it."""
    star = _STAR_PREFIX.match(name)
    if star and star.group(2).strip():
        return star.group(2).strip()
    if processor == "PayPal":
        for pattern in _PAYPAL_PURPOSE:
            match = pattern.search(purpose)
            if match and match.group(1).strip() and not _GENERIC_INNER.match(fold(match.group(1))):
                return match.group(1).strip()
    return None


def payment_processor(counterparty: str) -> Optional[str]:
    """The payment service a counterparty is (PayPal, Klarna, …), else None. A booking paid through one is not a
    debit of the merchant itself: its mandate belongs to the payment service (api-contract §3.7, the letter)."""
    folded = fold(squash(counterparty))
    return next((label for pattern, label in _PROCESSORS if pattern.search(folded)), None)


@lru_cache(maxsize=20000)
def normalize_merchant(counterparty: str, purpose: str = "") -> Merchant:
    """Resolve a counterparty (and, for processors, the purpose) to a merchant. No direction marks (QA-11)."""
    name = squash(strip_bidi(counterparty))
    purpose = squash(strip_bidi(purpose))
    folded = fold(name)
    via: Optional[str] = None

    processor = next((label for pattern, label in _PROCESSORS if pattern.search(folded)), None)
    if processor:
        inner = _inner_merchant(name, purpose, processor)
        if inner is None:
            # Klarna and others often name the shop only in the purpose.
            brand = _match_brand(fold(purpose))
            if brand and brand[0] not in _GENERIC_LABELS:
                return Merchant(brand[0], alnum_key(brand[0])[:40], brand[1], processor)
            fallback = "online" if processor in ("PayPal", "Klarna") else None
            return Merchant(processor, alnum_key(processor), brand[1] if brand else fallback)
        via = processor
        name, folded = inner, fold(inner)

    if _GENERIC_NAMES.match(folded) and purpose:
        # No usable counterparty (some card bookings): fall back to the purpose text.
        brand = _match_brand(fold(purpose))
        if brand and brand[0] not in _GENERIC_LABELS:
            return Merchant(brand[0], alnum_key(brand[0])[:40], brand[1], via)
        name = purpose[:60]
        folded = fold(name)

    brand = _match_brand(folded)
    if brand and brand[0] not in _GENERIC_LABELS:
        return Merchant(brand[0], alnum_key(brand[0])[:40], brand[1], via)

    display = clean_name(name) or (brand[0] if brand else "Unbekannt")
    return Merchant(display, alnum_key(display)[:40] or "unbekannt", brand[1] if brand else None, via)
