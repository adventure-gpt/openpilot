# Sharing places to the car, address search, and the calendar

IDEAS.md idea 10. Tried off the car only: no phone, 3X or car has run any of it yet.

## Sharing from a phone

The phone page (Use Phone on the 3X) has a **Set up sharing** section with the address, a token and the steps for an iPhone Shortcut and for
HTTP Shortcuts on Android. Then: Share, "Send to car", and one line comes back ("Sent to your car: Boston Public Library").

- Reads Google Maps (short and long links), Apple Maps (including `maps.apple/p/...`), `geo:`, OpenStreetMap and Waze links, and plain text with a
  name and address. A pasted link also works in the page's search box.
- If it isn't clear which place is meant, nothing is sent; the candidates wait on the page for 15 minutes.
- Setting: **Places Shared from Your Phone** (`WhiskersPhoneShare`, on). It only answers someone with a token.
- The Shortcut's token (`WhiskersShareToken`) can send a place and nothing else. **New token** on the page replaces it.
- Links are only opened when they don't say where they lead: https only, the map services' own hosts at every redirect, no private addresses, no
  cookies, 5 redirects, 512 KB, 12 s. Only Apple's place pages are read. What was shared is not logged.
- A ready-made `.shortcut` file isn't offered: iOS 15 and later only imports signed ones, and signing needs a Mac and sends the file to Apple. The
  manual steps are seven short ones.

## Away from home (Tailscale)

**Phone Page Away from Home** (`WhiskersTailnetPage`, off) also answers Tailscale's addresses. IPv4 ones only count when they arrive on the
`tailscale0` interface, because phone networks use the same range. Without that interface (userspace networking, `WhiskersCloudProxy` set),
Tailscale's connections come from the device itself, which then also needs the setting. The page server listens on IPv4.

## Calendar

Paste a private iCal address on the page (`WhiskersCalendarUrl`, off while empty, never logged). The device reads it at most every 15 minutes while
parked (car off, or standing in Park). The next event within 3 hours whose location the search knows for sure appears on the page and at the top of
the recent destinations. Event titles are not stored. Daily and weekly repeats work, with their exceptions and time zones; monthly and yearly
repeats only count their first date. All-day events and online meetings are left out. The calendar runs inside the phone page's server, so it needs
Navigation and the phone page to be on.

## Address search

A search service that lacks a house number answers with the bare street, and that used to stop the search before the next service was asked.
Results are now checked against the house number, street, town and state asked for (`selfdrive/navigation/address.py`):

- "nh", "N.H." and "New Hampshire" (every state, and the usual abbreviations) are sent as the same query.
- While no result matches, the next service is asked, then the query as typed. At most two rounds, about 12 s.
- If nothing matches, the closest result says how it differs ("Closest match: the map has no number 5 here").
- A name alone ("coffee") behaves as before.

The free services differ: Photon has house numbers mapped by OpenStreetMap volunteers; Nominatim also has the US Census ranges, so it finds many
home addresses Photon doesn't. With a Mapbox token, Mapbox is asked first.

## How it was checked

`test_geocode.py` (recorded Photon and Nominatim answers for public addresses), `test_share.py`, `test_calendar.py`; the page in a headless browser
at phone size; the 3X result list in `ui_shots.py`.

## Only a real phone or the 3X can answer

- What exactly Google Maps and Apple Maps hand a Shortcut on today's iOS and Android, and whether the steps match the apps' current labels.
- Whether iOS asks for local network permission, and how that goes.
- Whether short links still redirect the same way from the car's connection (a cookie question page is handled but not seen live).
- Whether the calendar thread sees the car as parked as expected.
