# eSIMs on the 3X

Settings, Network, **eSIM**. For a data plan of your own, so that the 3X has internet away from Wi-Fi: search, directions, traffic and updates.
The page asks nothing of comma: no comma prime, no comma connect, no account. It talks to the SIM chip in the 3X and to the server of the carrier
whose code you give it.

## What it shows

At the top, whether mobile data works right now: **Connected** with the carrier, LTE or 5G and the signal, or **Not Connected** with the reason, as
far as the modem knows one. The modem's **IMEI** is shown there too, for a data plan that asks for it. Below that every eSIM on the chip: its name, the carrier if you gave it another name, its ICCID (the SIM's number, which
a carrier may ask for), and which one is **IN USE**. The chip can hold several. One is used at a time.

A 3X comes with one eSIM from **Webbing**. It is comma's, for comma prime. With that subscription it is the 3X's internet away from Wi-Fi: only the
carrier, nothing goes to comma over it ([NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md)). Without it, it found no network on the desk. It stays on the chip: the page
has no Rename or Delete for it, and the code below the page refuses to delete it too. You can always switch back to it.

## Add one

You need a plan with **data** that comes as an eSIM with a **QR code** or an activation code (`LPA:1$...`), and Wi-Fi for the installation.

1. **Scan a QR Code**, and hold the code in front of the camera next to the screen, 4 to 8 inches (10 to 20 cm) away. On a phone, make the code
   large and the screen bright. The picture on the 3X is enlarged; the code only has to be in it, not in the middle.
   Or **Type the Code**. It is the text of the QR code, which carriers usually print beside it. A link that ends in `carddata=LPA:1$...` works too.
2. Check the server it names, and tap **Install**. This takes up to a few minutes. Most codes work **once**: afterwards the eSIM is on this
   chip, and deleting it there means asking the carrier for a new code.
3. **Use Now** switches to it. The mobile connection is gone for about a minute.
4. If the top of the page doesn't say Connected after a few minutes: Back, Advanced, and turn on **Enable Roaming**, or enter the **APN** the carrier
   names. Travel eSIMs nearly always need roaming.

A carrier may tie a plan to phones and refuse a device like this one. Ask for a data-only plan, or one for tablets or IoT, and give the IMEI if they want
it.

## Switch, rename, delete

- **Use** switches to another eSIM. It needs no internet.
- **Rename** gives it a name of yours, up to 20 characters. Blank brings the carrier's name back.
- **Delete** asks first, and needs internet, because the carrier is told. The one in use can't be deleted; switch first.

Nothing happens without a tap and a confirmation. While the car is on, the page only shows: the buttons are gone, and the scanner and every question
close when the car is switched on. If the screen goes home during an installation, it goes on, and the page says how it ended the next time you open
it.

## When it says no

| It says | What to do |
|---|---|
| This is not an eSIM code | It is another QR code, such as a link to the carrier's app. Ask for the one that starts with `LPA:1$` |
| The carrier wants a confirmation code | Not supported yet. Ask for an eSIM without one |
| This code was used before | If the eSIM is in the list, tap Use. If not, the carrier has to send a new code |
| The server could not prove that it belongs to a carrier | The code is wrong, or not from a carrier. Only servers with the GSMA's certificate are accepted |
| The SIM chip doesn't answer properly | Wait a minute and try again, then restart the 3X |
| This SIM card can't hold eSIMs | Another SIM card is in the slot. An ordinary one doesn't need this page |

## What has been tried

The page was tapped through in tests with a made-up SIM chip, modem and camera picture. On a real 3X the chip was only read: one Webbing eSIM, in use,
no network. **No real code has been scanned, installed, switched to or deleted with it yet.** The first real one is best done at the desk, on
Wi-Fi, with a cheap data-only plan. If it fails, the page says why, and `device.py logs --problems` has the details.

## For whoever works on it

`openpilot/selfdrive/ui/whiskers/esim.py` is the page and `esim_text.py` what it understands and says. The work is done by upstream's
`CellularManager` and `common/esim`, the same as on the comma four. Two changes there: an installation is reported to the carrier right away, as
upstream's own command line tool does it, and the error itself is kept beside its text. The page neither logs nor saves activation codes.

The scanner turns on the cabin camera with `IsDriverViewEnabled`, and its infrared light off. While that is on, the car can't start driving, so
it is on only as long as the scanner is on the screen. The pictures go to the QR decoder and nowhere else.

`python -m unittest openpilot.whiskers.tests.test_esim` taps through the real page on a screen without a display, with a made-up SIM chip, and
`ui_shots.py` makes pictures of it.
