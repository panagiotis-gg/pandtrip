# Architecture and roadmap

Agreed design for the trip-planning app. Nothing is built yet. The stack and conventions follow
`debt_collector`, so the same tools, hosting and patterns apply.

## Core problem

Places saved in Google Maps get forgotten, because the pin isn't seen at the right moment. A saved
place therefore stays visible until it is visited or dismissed. Every feature either supports that or
supports moving around a city.

## Decisions

| Topic | Decision |
|---|---|
| Users | Personal first, possibly a product for travellers later |
| Cost | Free. No paid APIs. AI itineraries deferred until a free or acceptable-cost option exists |
| Platform | One installable web app (PWA) for iPhone and the desktop browser, installed from Safari with Add to Home Screen. No App Store |
| Who builds it | The owner, in Python and Django |
| Coverage | Everywhere. A city's data is downloaded to the phone when it is added to a trip |
| Languages | Greek and English, Greek as the default |
| Place data | Free open sources (OpenStreetMap, Wikidata) plus the user's own additions |
| Google Maps saved places | Imported from a Google Takeout export, matched to open data, keeping each Google Maps link |
| Offline | View **and edit** everything saved; changes sync when back online |
| Map | No map inside the app. A list with distance and direction; tapping opens Google Maps for directions |
| Offline map | When a trip is created, remind the user to download the city in Google Maps |
| Location | Read only when the user asks, or while the app is open |
| Background nearby alerts | Not possible for a web app on iPhone. Replaced by planning suggestions, a near-me list and a morning summary (C3). A native app (Apple developer account, about $99 a year) is the upgrade path if that proves insufficient |
| Transport | Walk, public transport, bike, car, ride-hailing. Mode and preference (cheapest, fastest, least walking) chosen per leg |
| Transit fallback | Where no free transit data exists: walking, cycling and driving estimates, and Google Maps for transit |
| Tickets and ride-hailing | Link buttons to the museum's site or the ride-hailing app, no booking inside the app |
| Transport tips | Wikivoyage plus the user's own. English shown when no Greek version exists; Greek for cities the user curates |
| Scheduling | Exact times, conflict warnings and re-planning |
| Trips | Mostly one city, sometimes several |
| Collaboration | Shared trips with co-editing, committed as the first release after the MVP |
| Accessibility | Vision: the phone's text size, strong contrast, colour never the only signal, screen reader in both languages, large tap targets |
| Hosting | Render and Neon free plans, with nightly GitHub Actions backups, as in `debt_collector` |

## Features

### MVP

| ID | Feature | Inspired by |
|---|---|---|
| C1 | Saved places with status `want`, `scheduled`, `visited`, `dismissed`, plus category, note, priority and tags | Lonely Planet (save, collection, itinerary) |
| C2 | Google Takeout import: match to open data, review uncertain matches, keep Google links and list names as tags, skip duplicates on re-import | The core problem |
| C3 | Reminders about unvisited places: (a) suggestions while planning a day, for unscheduled places near its route; (b) a near-me list shown when the app opens; (d) an opt-in morning summary per trip, built from the day's plan | Within10, YourPigeon |
| C4 | Day-by-day itinerary with exact times; warnings for closed places, too little travel time and overlaps | NexTrip, Tripomatic |
| C5 | Transport mode per leg, with estimated time and distance | NexTrip, Citymapper, Tripomatic |
| C6 | Opening hours checked against scheduled times | NexTrip, CloudGuide |
| C7 | Location pins: save where I am (hotel, car, meeting point), with distance and direction back | YourPigeon |
| C8 | Re-plan a day: skip, move or delay a stop; later stops shift; skipped places return to `want` with other days suggested | Gap in existing apps |
| C9 | Offline: the trip's data on the phone, offline edits, sync | YourPigeon |
| C10 | Open in Google Maps for directions; reminder to download the offline map | Owner's choice |
| C11 | Greek and English: interface, place names, search ignoring accents and matching Greek and Latin spellings | Owner's requirement |
| C12 | Vision accessibility | Owner's requirement |

### Release 2 (committed)

| ID | Feature |
|---|---|
| S1 | Shared trips with co-editing and roles (owner, editor, viewer). Offline edits to different stops merge; the same stop edited by two people asks which version to keep |

### Later

| ID | Feature | Inspired by | Note |
|---|---|---|---|
| S2 | Highlights from interests and ratings, with a mainstream or hidden-gems switch | Lonely Planet, NexTrip | Simple scoring, no AI. Hidden gems need curating |
| S3 | Transport tips per city and mode: passes, payment, bike share, parking, safety, night travel | NexTrip, Citymapper | Wikivoyage plus own tips |
| S4 | Route preference per leg | Citymapper ("Walk Less") | |
| S5 | Cost estimate per leg | Citymapper | Transit fares where open data exists; ride-hailing only roughly or as a link |
| S6 | Trips across several cities, with travel days | NexTrip | |
| S7 | Museums: open-now filter, exhibitions, ticket link | Divento, CloudGuide | Exhibitions are curated, as no free source exists |
| S8 | Share a pin by QR code or link | YourPigeon | |

### Not planned

| Feature | Reason |
|---|---|
| Ticket booking inside the app | Needs partner deals and payments; a link covers most of the value |
| Live ride-hailing prices | Restricted APIs, and not free |
| AI itineraries | Ongoing cost |
| Map inside the app | Storage and effort; the list and Google Maps replace it |
| Background nearby alerts | Impossible for a web app on iPhone; needs a native app |

## User flow

1. **Collect, at any time.** Import from Google Takeout and review uncertain matches, or save places
   by hand or from highlights. Every place starts as `want`.
2. **Create a trip.** Name, cities and dates. The app downloads those cities' data, reminds the user to
   download them in Google Maps, offers the morning summary, and lets the owner invite companions with a link.
3. **Plan each day.** Unscheduled saved places near the route are highlighted. Places are dragged into
   time slots. Each leg gets a mode and preference, with time, distance and cost where known. Closed
   places, tight transfers and overlaps are flagged.
4. **Travel day, online or offline.** Today's list, with each stop opening Google Maps. Pin the hotel
   or car. Mark stops visited. The near-me list appears when the app opens. When plans change, skip,
   move or delay a stop, and later stops shift. Edits sync when back online.
5. **Afterwards.** Unvisited places are moved to a later day or trip, or dismissed.

## Stack

As in `debt_collector`: Django LTS, PostgreSQL, server-rendered templates with HTMX, Bootstrap,
pytest, ruff, Docker, GitHub Actions CI and backups, Render and Neon free plans.

### Offline: the main difference from `debt_collector`

`debt_collector` keeps almost nothing on the phone. This app needs a whole trip on the phone, readable
and editable offline, which server-rendered pages can't provide. So the app is split in two:

- **Planning screens** (collect, import, plan days and legs) are ordinary Django and HTMX pages and
  need a connection.
- **Travel-day screens** (today, saved places, near me, pins, mark visited, reorder, notes) are a small
  JavaScript part that reads and writes the phone's IndexedDB. It is a larger version of
  `debt_collector`'s `offline-page.js`.
- **Offline edits** wait in a queue. Each carries a `client_id` chosen by the phone, so a retry can't
  apply twice, and the record's `version`, so the server can tell when someone else changed it first.
  iOS has no background sync, so sending needs the app open.
- **Logging out wipes the phone's copy**, because the trip data includes the hotel pin.
- The app asks iOS for persistent storage. iOS can still clear a web app's storage when the phone is
  very low on space, which would lose edits not yet sent.

### External services

All free, and all to be checked before building, since terms and limits change.

| Need | Candidate | Limits to respect |
|---|---|---|
| Place search and details | OpenStreetMap, through Nominatim and Overpass | Fair-use limits, such as one Nominatim request per second; attribution |
| Walking, cycling and driving time | openrouteservice (free key, optional: `ORS_API_KEY`) | Daily request cap; without a key, times are estimates |
| Public transport time | Transitous | Coverage varies by city; Google Maps link as the fallback |
| Transport tips | Wikivoyage | Attribution; licence conditions if this becomes a product |
| Morning summary | Web Push, sent by a scheduled GitHub Actions job, because Render's free server sleeps | On iPhone, only once the app is on the Home Screen |

### Google Takeout import

Google offers no free way for an app to read saved lists, so the import works from an export the user
downloads. Starred places come with coordinates and address. Custom lists come mostly as a name and a
Google Maps link, so the user picks the city and each place is searched for by name there. Confident
matches are added, uncertain ones wait for review, and unmatched ones are kept with their name, note
and link. It follows `debt_collector`'s statement import: a batch is reviewed before anything is final,
and a hash stops duplicates on re-import. Google has changed the export format before, so the reader
stays in its own module.

## Data model

```text
User               id, email UNIQUE, display_name, locale(el|en), is_active
Preferences        user, interests, default_modes, mainstream_or_hidden

Place              id, name_el, name_en, category, lat, lon, source(osm|google_import|own),
                   external_ids, google_maps_link, match(confirmed|uncertain|unmatched),
                   refreshed_at
OpeningHours       place, rule text, parsed weekly hours
MuseumInfo         place, ticket_link                                   -- S7
Exhibition         place, title_el, title_en, starts_on, ends_on        -- S7, curated

SavedPlace         id, user, place, status(want|scheduled|visited|dismissed), priority,
                   note, tags, trip NULL, version
                   UNIQUE(user, place)
ImportBatch        id, user, imported_at, file_hash, added, skipped, uncertain

City               id, name_el, name_en, country, transit_data_available
Trip               id, name, created_by, nearby_summary_on, version
TripCity           trip, city, starts_on, ends_on, offline_downloaded_at
TripMember         trip, user, role(owner|editor|viewer), joined_at, left_at
Trip.invite_token  one shared link per trip; opening it signed in and tapping Join makes an editor;
                   the owner can make a new link (the old one stops) or remove people
TripCity.stay_*     where the group sleeps in each city (name, lat, lon), set from the map or the
                   city's page; the map's ⌂ button gives distance and rough times from the nearest
                   stay, worked out on the phone (travelLogic.fromStay, same speeds as routing.py)
TripMember.share_places  on by default: the person's saved places still to visit, in the trip's
                   cities (by locality), show to the others on the trip — on the trip page,
                   day suggestions, map and Today — without notes or tags. Others can plan them
                   or copy them to their own list, not change them.
Day                trip, date
ItineraryItem      id, day, place, starts_at, ends_at, status(planned|done|skipped|moved),
                   client_id UNIQUE NULL, version
Leg                from_item, to_item, mode, preference, minutes, metres, cost NULL,
                   estimated_at

LocationPin        id, user, trip NULL, type(hotel|car|custom), lat, lon, label, saved_at, shared
TransportTip       city, mode, category, language(el|en), source(wikivoyage|own), text

ChangeLog          id, actor, entity_type, entity_id, action, before JSON, after JSON, at
```

### Rules

- **Status loop.** Scheduling a saved place creates an itinerary item. A `done` item makes the place
  `visited`; a `skipped` one returns it to `want`. Nothing disappears silently.
- **Leg estimates** are stored when the day is planned, so they're still there offline.
- **Language fallback.** Show the user's language, and the other one when it's missing.
- **Highlights** are calculated when asked for, not stored.
- **Co-editing is prepared from the start.** Trips have members and roles, and every change goes into
  `ChangeLog`, even while there is only one user. Edits carry a `version`, so a stale change can't
  overwrite a newer one.
- **Layout rules from `debt_collector` apply:** all writes go through `services.py`, every read starts
  from what the user may see, and another user's trip returns 404.

### As built in M1

- Fields arrive with the milestone that uses them, so M1 left out `City.transit_data_available`,
  `Trip.nearby_summary_on` and `TripCity.offline_downloaded_at`.
- A trip has no dates of its own. They come from its cities (`TripCity`, reached as `trip.stops`), and
  every trip has at least one city. A city's end date can't be before its start, which the database
  also enforces.
- Cities are typed by hand. A typed name is stored in the language it was typed in, and a city
  already known by either name and the same country is reused. M2 didn't need city coordinates,
  because place search sends the city's name along with the query.
- Roles: owners and editors change a trip, viewers only read it, and only the owner deletes it.
  Deleting sets `deleted_at` and hides the trip everywhere; the row stays, so an admin can undo it.
- `ChangeLog` also stores `trip_id`, so a trip's history can be read in one query in release 2.
- Trips stay out of the admin site, so staff can't browse other people's plans. Cities are there.

### As built in M2

- `Place` is shared: two people saving the same OpenStreetMap object point at one row, kept
  unique by `(osm_type, osm_id)`. Each person's view of it is their own `SavedPlace`.
- Saving a result runs the search again on the server, answered from the cache, so what's stored is
  what the map said, never what the browser sent back.
- Statuses: people choose *want*, *visited* or *not going* (stored as `dismissed`). *Scheduled*
  comes only from the itinerary in M4. The list shows *want* and *scheduled* by default.
- `must_see` replaces a numeric priority: must-see places sort first and show a star with a
  spoken label, so colour or the star is never the only signal.
- Search, in `apps/core/text.py`, reduces names, city, address and tags to one plain Latin form, so
  accents, case and Greek or Latin spelling don't matter. Greeklish variants are merged (η, ι and υ
  as *i*; χ as *h*; ω as *o*), which also merges a few English spellings; both sides are reduced
  the same way, so matches still work.
- Nominatim is called only from the server, at most once a second per process, with results cached
  for a day, a `NOMINATIM_USER_AGENT` that identifies whoever runs the app, and attribution under
  every result. Searches run on submit, never as you type, as its policy requires.
- OpenStreetMap's `opening_hours` is kept as written; M4 reads it for conflict warnings. Websites
  that aren't http or https addresses are dropped.
- Directions link to Google Maps by coordinates, or by name and address for places added by hand.

### As built in M3

- Uploads: the whole Takeout zip, one list's CSV, or `Saved Places.json`, up to 20 MB. From a zip,
  only CSVs under a `Saved` folder and `Saved Places.json` are read. Sizes are checked from the
  archive's directory before unpacking, each file is capped at 5 MB, and an export may hold at most
  2,000 places. Columns and fields are matched by name in any case, with both known layouts of
  `Saved Places.json`.
- Coordinates come from the JSON, or from the link of a dropped pin (`/search/lat,lon`, `@lat,lon`,
  `!3d…!4d…`). 0,0 means unknown.
- Every entry gets an `import_key` from its Google link without the view details (or name and
  coordinates when there's no link). Saved places keep it, so a newer export skips what's already
  there; uploading the very same file again opens the first import instead.
- Matching, in `apps/imports/matching.py`: with a pin, a result within 150 m whose name is at
  least similar is a match; without one, exactly one result with the same name is. Anything else
  that's alike waits for the person to choose, with up to three candidates, plus *keep as in
  Google Maps* and *don't import*. Nothing alike at all is kept as it came, as a Google place.
- Rows are matched about one a second, as Nominatim allows, so the import page asks for the next
  few every moment while it's open (htmx), and continues later if closed. With scripts off, a
  Continue button does the same. Rows are locked while matched, so two open tabs don't repeat one.
- Imported places keep their Google link. The place page offers *Directions* and *Open in Google
  Maps*, which opens that link.
- **After the first real export** (a Greek account), three things changed. Takeout names columns,
  folders and files in the account's language («Τίτλος, Σημείωση, URL…», `Χάρτες (τα μέρη
  σας)/Αποθηκευμένα μέρη.json`), so columns are recognised by heading in several languages or by
  Google's fixed order, and every CSV and JSON in the zip is read by content, not name. Starred
  places whose details Google lost (no name, 0,0, Google's own "no location information" text as
  the comment) are recovered from their link's search text or coordinates, or kept with the link
  alone; that text is never kept as a note. A file only partly read before can be uploaded again.
- **Cities per list**: most list entries have no pin, so the city decides the matches. After
  upload, each list gets a city, guessed from its name ("Activities in London" → London,
  «Φαγητό στην Αθήνα» → Αθήνα) or taken from the one typed, and matching waits until the person
  has seen and confirmed them. Afterwards any list can be searched again with a city: its unsure
  entries, and those kept as in Google Maps, are searched again, and an entry found is upgraded in
  place (`rehome`), keeping status, note, tags and planned stops; if the map's place was already
  saved, the two become one. Lists mixing many cities stay hard to match by name alone.

### As built in M4

- There's no `Day` table. A trip's days come from its cities' date ranges, and a travel day belongs
  to both cities. `ItineraryItem` holds the date itself; a day only needs its own row if days later
  get notes of their own.
- An item points at the shared `Place`, so companions will see it, and at the `SavedPlace` of
  whoever added it, whose status follows the plan: *want* becomes *scheduled* when planned,
  *visited* when ticked off (and back when unticked), and *want* again when removed, unless it's
  planned on another day too. A place already visited or marked *not going* keeps its status.
- An item without a place needs a title, such as lunch or a hotel check-in; the database enforces
  one of the two. An end time earlier than the start means the visit runs past midnight.
- Adding a stop without an end time gives it a usual length: two hours for museums, an hour and a
  half for parks, an hour otherwise. The next stop is offered from where the last one ends.
- The place list on a day shows places in that day's cities first, comparing the place's locality
  with both names of the city.
- Warnings, worked out on every view and never stored: a visit while closed or running past
  closing; a stop that starts before the previous one ends; and too little time to walk from the
  previous stop, judged by straight-line distance stretched by a third at 4.5 km/h, ignored under
  five minutes. M5 replaces the walk with each leg's real mode and route.
- Opening hours (`apps/places/hours.py`) read the weekly part of OpenStreetMap's syntax: day
  ranges and lists, several time ranges, past-midnight hours, `off`, and `24/7`. Later rules
  replace earlier ones for the days they name. Anything with months, dates, weeks or sun times
  gives *unknown*, and unknown never warns. Public-holiday rules are skipped.
- `client_id` is on items already, ready for offline edits in M6.

### As built in M5

- There's no `Leg` table. Each stop holds how to get there from the stop before: `travel_mode`,
  plus the worked-out `leg_minutes`, `leg_metres`, `leg_source` and the place and mode they were
  worked out for. When the stop before changes, or the mode does, the leg is worked out again the
  next time the day is shown. Legs are derived data, so they carry no version or history, but
  they're stored so they're still there offline (M6).
- Modes: on foot, public transport, bicycle, car, and taxi or ride-hailing.
- Times (`apps/trips/routing.py`): without setup, an estimate from straight-line distance,
  stretched for winding streets, at a typical city speed per mode, plus time before moving (waiting
  for a bus or a ride, parking). With `ORS_API_KEY` set, a free openrouteservice key, walking,
  cycling and driving use real routes, cached for a week; any failure falls back to the estimate.
  Public transport is always an estimate, because no free service covers every city, and the leg
  links to Google Maps' connections instead. Estimates are labelled as such.
- Each leg links to Google Maps directions in its own mode, from the previous stop. Taxi legs also
  offer an Uber link with the stop as the destination. Bolt has no public web link to open it with a
  destination, so it isn't offered.
- Time warnings now use the leg's own mode and time.
- A card on the trip page lists each city not yet marked as downloaded in Google Maps, with a link
  to the city there. Marking one (`TripCity.offline_map_at`) is shared by everyone on the trip.
- Not done yet: the cheapest, fastest or least-walking preference (S4) and costs per leg (S5).

### As built in M6

- **Today** (`/today/`) is the travel-day screen and the installed app's start page. Its HTML holds
  no trip data; `today.js` draws everything from the phone's copy, so it looks the same online and
  offline. It opens on today when a trip covers it, otherwise on the next trip's first day, and
  shows the day's plan with legs and warnings, the saved places still to visit in that day's
  cities, and pins. Other pages still need a connection; offline they show a page pointing to
  Today.
- The phone's copy is a **snapshot** (`/today/snapshot/`, built in `apps/travel/snapshot.py`):
  current and upcoming trips with their plans, legs and warnings, the person's saved places except
  those marked *not going*, and their pins, in their language. It lives in IndexedDB
  (`travel-store.js`) and is fetched on every signed-in page while online.
- **Changes made on the phone** are shown at once (`travel-logic.js` applies them to the copy),
  queued in IndexedDB in order, and sent to `/today/sync/` when online. Possible changes: tick a
  stop off or back, edit a stop's note or time, mark a place visited, edit a place's note, add or
  remove a pin. Each carries an `op_id` the phone chose; the server keeps each answer in `SyncOp`,
  so a change sent twice applies once. iOS has no background sync, so changes go out the next time
  the app is open online.
- **Conflicts**: every change says which version it started from. A change to something changed
  elsewhere since isn't applied; the phone lists it under "Changed somewhere else" with *keep
  mine* (sent again on top of the newer version) or *keep theirs*. Changes to different records
  never conflict. Changes the server refuses, such as to a stop that was deleted, are listed with
  the reason.
- **Pins** (`LocationPin`): hotel, car or a plain pin, saved from the phone's location with its
  accuracy, linked to the current trip. "How far is each pin from me?" reads the location once and
  shows distance and compass direction; each pin links to walking directions in Google Maps. The
  location is read only when one of those buttons is tapped.
- **Storage**: the app asks the browser to keep its storage. Logging out deletes the IndexedDB copy
  and the kept Today page before leaving; another person signing in on the same phone also wipes
  the previous copy. The service worker keeps the app's files, the offline page and the empty Today
  page, and never trip data.
- The pure phone-side logic has its own tests in `tests/js`, run with Node in CI.

### As built in M7

- **Suggestions while planning (C3a)**: each day page lists up to five saved places still marked
  *want* within 1 km of that day's stops (done stops count, skipped ones don't), must-sees first,
  each with one tap to add it right after the stop it's nearest to. A day without pinned stops
  lists the waiting places whose city matches the day's city instead. That match compares names,
  so a city typed in Greek doesn't match places whose address gives it in Portuguese; distance
  needs no names.
- **Near me (C3b)**, on Today: saved places to visit within 1.5 km of where the person stands,
  must-sees first, with distance, compass direction, directions, and a *visited* button. It works
  offline from the phone's copy. Location is read when the button is tapped, or by itself when
  the screen opens only if the person has already allowed location for the app.
- **Morning summary (C3d)**: opt-in per person and trip (`TripMember.morning_summary`), by web
  push. The text is built from the day's plan, so it needs no location: the number of stops and
  the first, plus saved places near them. Push needs `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and
  `VAPID_SUBJECT` (keys from `manage.py vapid_keys`); without them the switch isn't shown. Free
  hosting sleeps, so `.github/workflows/morning.yml` runs `send_morning_summaries` daily at 05:00
  UTC against the database, and skips itself until its secrets are set. Phones that unsubscribed
  are forgotten on the next send. "Today" is the server's date, set by `TIME_ZONE`, not each
  trip's own time zone. On iPhone, notifications need the app on the Home Screen.
- **Re-planning (C8)**, on the day page and offline on Today: *skip* strikes a stop out and sends
  its place back to *want* unless it's planned elsewhere, then names the trip's quietest days;
  *put back* undoes it; *+15′* and *+30′* move the stop and every later planned stop that day.
  Only the tapped stop's version is checked, because "everything after this, later" still holds if
  a companion moved one of the later stops. Moving to another day stays on the stop's edit page.

### Added after M7: photos, descriptions, nearby sights, city filter

Asked for after the first real import. Google's star ratings and photos were turned down in favour
of free sources, because Google's Places service needs a billing account and its terms forbid
keeping ratings.

- **City filter** on the places list: the cities the person's places are in, busiest first, plus
  "No city" for places kept as in Google Maps.
- **Photos and descriptions** (`apps/places/wiki.py`): OpenStreetMap links many sights to Wikidata.
  From there come a Commons photo (property P18) and the Wikipedia articles, whose summaries are the
  description in Greek and English, falling back to the other language. Looked up once per place,
  the first time its page opens, or for all at once with `manage.py fill_place_details`; places
  saved earlier ask OpenStreetMap for their links first. Photos are shown from Wikimedia's servers
  with a link to their Commons page; Wikimedia serves thumbnails only in standard widths (500 and
  250 are used). Cafés and shops rarely have any of this and show a category icon.
- **Listen**: the place page reads the description aloud with the phone's own voice
  (`speechSynthesis`), which is free and works offline; iPhones include a Greek voice.
- **Worth seeing nearby** (`apps/places/nearby.py`): Wikipedia's search by location, within 800 m
  of a place with a pin, in the person's language first and English to fill in, each with photo,
  one-line description and a save button. Only articles whose title or description names a thing
  to see (museum, church, statue, park, square… in Greek and English) are kept, so districts,
  stations, schools and events are left out. Major sights (articles of 15 kB or more) come first,
  then the closest. There are no star ratings. Saved sights
  become places of source *wiki*, or reuse a place already known by the same Wikidata id.
  OpenStreetMap's Overpass service was tried first, but its free servers were busy or down.
- Content Security Policy allows images from `upload.wikimedia.org` and `thumb.wikimedia.org`.
- Not offline yet: photos and descriptions aren't in the phone's copy for Today.

### As built in M8

- **Accessibility**: every main screen was checked at phone size, in light and dark mode, for
  missing names and labels, images without alternative text, tap targets under 44 points and text
  contrast under WCAG's 4.5:1. Fixes: outline and link buttons use the app's own colours (Bootstrap's
  fell to about 4:1), standalone links are 44 points tall, and on iPhone the text follows the size
  chosen in Settings (Dynamic Type) through `font: -apple-system-body`.
- **Security**: push subscriptions are accepted only at the push services browsers use (Apple,
  Google, Mozilla, Microsoft), since the server later sends requests to them. Uploads over the limit
  are refused before the body is read. Place searches and nearby lookups are limited to 20 a minute
  per person, so one person can't take the shared OpenStreetMap allowance. Checked and fine: no
  tracked secrets, Django's deployment checks pass, no known vulnerable dependencies, all writes
  need a CSRF token, every read is scoped to its owner, links from imports and Wikipedia are
  limited to https, and pages build data into the DOM as text only.
- **Production rehearsal**: the Docker image was run in production mode against the local database:
  health check, pages, compressed versioned static files, service worker and security headers all
  as expected. The service worker's cache is now named after the versions of the files it keeps, so
  each deploy replaces the old cache instead of adding to it.
- The deploy itself needs the owner's Render and Neon accounts; `docs/deploy-render.md` has the
  steps.

### Added after M8: positions for places without one

Places kept as in Google Maps (no match on the map, often category "Other") and places added by
hand had no position, so they never appeared in "Near me", the suggestions or the sights nearby.
Their page now has a **Position** section:

- **Find it on the map** (`/places/<id>/locate/`) searches OpenStreetMap for the place's name and
  city, and the chosen result replaces the kept place through `rehome`, as a later import would:
  status, notes, tags and planned stops stay, and the map adds position, address and hours. It is
  also offered on map places, to fix an import that matched the wrong place.
- **Set it by hand** (`services.set_position`): numbers such as `37.9715, 23.7257` (Google Maps
  shows them on a long press), a Google Maps link that holds them, or "Use where I am now" from the
  phone; plus the city, which puts the place under the city filter. Only places of source *google*
  or *own* that nobody else has saved can be moved; map places keep the map's position.
- Moving a place, or replacing it, clears the travel times cached on stops to and from it, so they
  are worked out again. The places list marks places with no position.

### Added after M8: phone layout, map, gestures, flights and Google ratings

- **Phone layout.** The page no longer adds its own top and bottom padding on top of the safe
  areas, so nothing sits under the iPhone's notch or home bar. Screens share one look: a large
  title with a round "+" and the profile icon, chips that scroll sideways, cards on a warm grey
  page. The tab bar is Today, Trip (`/trips/current/`, the trip under way or next), Map, Places.
- **Gestures** (`static/js/gestures.js`). `.app-swipe` rows swipe right or left to submit a hidden
  form or follow a hidden link named in `data-swipe-right` / `data-swipe-left`; without scripts the
  same forms are buttons in a "More" menu. `data-swipe-prev` / `data-swipe-next` move between days.
  Bottom sheets open with `data-sheet-open` and fall back to `:target`. On a day of the plan a stop
  swipes right for done and left to skip; on the places list right opens the place on its
  "add to a day" buttons (`trips:add_place`, the day's next free time) and left marks it not going.
- **Map** (`/map/`, `static/js/map.js`, Leaflet with OpenFreeMap's vector map drawn by MapLibre GL, vendored
  strict-CSP build, so labels follow the app's language: `name:el`/`name:en`, then Latin letters;
  OpenStreetMap's pictures on phones without WebGL). An empty shell page, kept
  offline like Today, that draws pins and places from the phone's snapshot. Touch and hold makes a
  pin (hotel, parking or other); a pin's sheet moves it (drag, or tap the new spot), renames it,
  changes its kind or removes it. Edits are the `pin_update` sync change, so they work offline.
  Tiles need a connection; without one the sheet still lists the pins.
  The map is kept quiet, like Google Maps: OpenFreeMap's "liberty" style, small markers, and no panel until something is chosen. A search bar finds
  your pins and places as you type (`travelLogic.searchMap`, offline), goes to typed coordinates,
  or to a pasted Google Maps link, and offers a search of the whole map on the Places screen. A
  chosen place's sheet loads its photo, Google rating, Wikipedia text and Listen from
  `places/<id>/card/`.
- **Google Maps links.** A phone's Share link (`maps.app.goo.gl/…`) holds no coordinates, so
  `apps/places/maplinks.py` follows it: only the short-link host is contacted, and only the address
  it redirects to is read, never Google's pages. Long links are read as before. This works for a
  place's position and, through `places/link-position/`, for pins on the map.
- **Flights, trains, ferries and coaches** are plan items of another `kind`, with a number, from
  and to, and three durations: how early to be there (`buffer_minutes`, 2 h before a flight by
  default), how long to get there (`access_minutes`) and how long to get out after arriving
  (`exit_minutes`). The item works out when to leave, when to be at the terminal and when you're out
  again, warns when the stop before runs into leaving, and the next stop is checked against the time
  you're out. Arrival earlier than departure means the next day.
- **Google ratings** (`apps/places/ratings.py`). Google's terms allow keeping a place's id but not
  its rating, so only `Place.google_place_id` is stored and ratings are fetched each time: on a
  place's page after it loads, and on the list for up to 20 places when asked. The first lookup is
  a Text Search near the place's position; later ones use the id. Each costs one request from
  Google's 1,000 free a month, and `GoogleUsage` stops the whole app at `GOOGLE_RATINGS_PER_DAY`
  (30) a day. With no `GOOGLE_PLACES_API_KEY` ratings are simply not shown.

## Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Google changes the Takeout format | Import breaks | Reader in its own module |
| Gaps in open data | Missing hours or small places | Unmatched places are still imported; hours can be added by hand |
| Little Greek on Wikivoyage | Tips mostly in English | English fallback; Greek for curated cities |
| Free transit data varies | No transit times in some cities | Other modes' estimates and Google Maps |
| No free exhibition data | Manual work | Curate only visited cities |
| Free plans change or sleep | Slow first load, or limits | Offline-first travel screens; move to a small VPS if needed |
| iOS clears storage | Unsent edits lost | Ask for persistent storage; sync whenever online |
| Becoming a product | Licensing | Attribute OpenStreetMap, Wikivoyage, Wikipedia and Commons photos; own content stays own |

## Roadmap

| # | Delivers | Covers | Status |
|---|---|---|---|
| M0 | Project setup from `debt_collector`: settings, CI, Docker, Render and Neon, backups, Greek and English, installable app shell, and the user model (needed before the first migration) | Foundation | Done |
| M1 | Accounts; Trip, TripCity, TripMember and roles; ChangeLog | S1 groundwork | Done |
| M2 | Places and saved places: OpenStreetMap search, statuses, tags, Greek and Latin search | C1, C11 | Done |
| M3 | Google Takeout import with matching, review and duplicate skipping | C2 | Done |
| M4 | Days and items with exact times, opening hours, conflict warnings | C4, C6 | Done |
| M5 | Legs: mode per leg, time and distance, Google Maps links, offline-map reminder | C5, C10 | Done |
| M6 | Offline travel day: IndexedDB copy, today screen, edits, pins, sync, conflict screen | C7, C9 | Done |
| M7 | Reminders and re-planning: planning suggestions, near me, morning summary, skip, move and delay | C3, C8 | Done |
| M8 | Accessibility pass, security review, deployment | C12 | Done, except the deploy itself |
| R2 | Co-editing with companions | S1 | |

M3 comes early so that everything after it can be tried on the owner's real Google pins.
