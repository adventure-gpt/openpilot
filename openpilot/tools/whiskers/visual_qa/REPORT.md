# Visual QA of the dashboards, 2026-12-29

What was looked at, in which browsers and sizes, what was found and what is still open. Addresses, real drives and pictures stay outside the repository.

**Result.** WhiskersCloud at `233bad938` and the agents page at `5f6413cd4` are in use, and every step works in every size. The four flaws that would have held them back are fixed.
One in WhiskersCloud's looks was found afterwards: at 768 px, and in the installed app sideways, a menu icon sits on the word "Cloud". The next version, `d40582d4a`, fixes that and passes. A real iPhone hasn't been tried.

## How

- Real browsers through Playwright, Chromium and WebKit, against the real servers with made-up drives, sessions and an account. Phones have touch; the "app" sizes also have an iPhone's safe areas (Chromium only).
- Every state gives a picture and measurements: sideways scroll, text cut off, targets under 44 px, things covered, console and network errors. Contrast and labels: axe-core on ten pages at 390.
- The pictures were looked at for the main states in most sizes, not every single one. The measurements cover all.
- The live pages: without an account in fresh browsers; signed in only in the owner's own browser, only reading, never typing a password.

| Script | For |
|---|---|
| `serve.py`, `serve_agents.py` | the two servers with made-up content, and switches for "PC off" and "busy" |
| `cloud_walk.py`, `share_walk.py`, `agents_walk.py`, `extras_walk.py` | the walks: pages; links, editor, formats, visitor; agents page; empty account, passkeys, long names, axe-core |
| `version_walk.py` | whether the app tells of a new version, and only then; also the step from the files in use now to the newest |
| `header_sweep.py` | whether WhiskersCloud's header fits at every width and with every notch |
| `outside_walk.py` | what somebody without an account sees at a real address |
| `findings.py`, `sheet.py`, `matrix.py`, `app_check.py` | sum up measurements, put pictures side by side, make the tables below, check manifest and icons |

## Pass and fail

"app" is the installed app with a notch, "land" a phone on its side. The number is how many states the walk reached; empty means not tried in that size.

- **pass**: the walk got everywhere, and `audit.js` found nothing of the kinds that are never right (sideways scroll, contrast, broken pictures, raw text, parts on top of each other in the header). Smaller things are in the list "Open".
- **flaw**: every step works, but there is one of those.
- "touching" was added last. For `233bad938` and the agents page every size with a menu was run with it. For `18adaec00` it was run at every size on some pages and on all sharing pages at 812:
  the flaw is there at 768, 812 and 852 as well, although the table says pass at 852.
- WebKit has no simulated notch, so its pass at 812 and 852 says nothing about an installed app on an iPhone.

### WhiskersCloud 233bad938, live, without an account

| | 320 | 375 | 390 | 414 | 430 | app393 | land844 | appland852 | 768 | 1280 | 1440 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Shared link, for a stranger, WebKit | pass (1) |  | pass (1) |  | pass (1) | pass (1) | pass (1) |  |  | pass (1) |  |
| Shared link, for a stranger, Chromium | pass (1) | pass (1) | pass (1) | pass (1) |  | pass (1) |  | pass (1) | pass (1) |  | pass (1) |
| Sign-in, WebKit | pass (2) |  | pass (2) |  | pass (2) | pass (2) | pass (2) |  |  | pass (2) |  |
| Sign-in, Chromium | pass (2) | pass (2) | pass (2) | pass (2) |  | pass (2) |  | pass (2) | pass (2) |  | pass (2) |

### WhiskersCloud 233bad938, made-up drives

| | 320 | 375 | 390 | 414 | 430 | app375 | app393 | appland812 | land844 | appland852 | 768 | 1280 | 1440 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PC off, busy or slow, WebKit |  |  | pass (3) |  |  |  |  |  |  |  |  |  |  |
| PC off, busy or slow, Chromium |  |  | pass (9) |  |  |  |  |  |  |  |  |  | pass (9) |
| Shared link, for a stranger, WebKit | pass (13) |  | pass (13) |  | pass (13) |  |  |  |  | pass (13) | pass (13) | pass (13) | pass (13) |
| Shared link, for a stranger, Chromium |  | pass (13) |  | pass (13) | pass (13) |  | pass (13) | pass (13) |  | pass (13) | pass (13) | pass (13) | pass (13) |
| Shared links, for the owner, WebKit | pass (11) |  | pass (11) |  | pass (11) |  |  |  |  | pass (2) | flaw: touching (11) | pass (11) | pass (11) |
| Shared links, for the owner, Chromium |  | pass (11) |  | pass (11) | pass (11) |  | pass (11) | flaw: touching (11) |  | flaw: touching (11) | flaw: touching (11) | pass (11) | pass (11) |
| Video editor, WebKit | pass (15) |  | pass (15) |  | pass (15) |  |  |  |  | pass (15) | flaw: touching (15) | pass (15) | pass (15) |
| Video editor, Chromium |  | pass (15) | pass (6) | pass (15) | pass (15) |  | pass (15) | flaw: touching (15) |  | flaw: touching (15) | flaw: touching (15) | pass (15) | pass (15) |
| Video formats, WebKit | pass (12) |  | pass (12) |  | pass (12) |  |  |  |  | pass (12) | flaw: touching (12) | pass (12) | pass (12) |
| Video formats, Chromium |  | pass (12) |  | pass (12) | pass (12) |  | pass (12) | flaw: touching (12) |  | flaw: touching (12) | flaw: touching (12) | pass (12) | pass (12) |
| Passkeys, Chromium |  |  | pass (9) |  |  |  |  |  |  |  |  |  |  |
| Sign-in, WebKit | pass (5) |  | pass (5) |  | pass (5) |  |  | pass (5) |  | pass (5) | pass (5) | pass (5) |  |
| Sign-in, Chromium | pass (5) | pass (5) |  | pass (5) | pass (5) | pass (5) |  | pass (5) | pass (5) |  | pass (5) | pass (5) | pass (5) |
| No drives yet, WebKit |  |  | pass (14) |  |  |  |  |  |  |  |  |  |  |
| No drives yet, Chromium |  |  | pass (14) |  |  |  |  |  |  |  |  |  | pass (14) |
| Without a connection, WebKit | pass (8) |  | pass (8) |  | pass (8) |  |  | pass (8) |  | pass (8) | flaw: touching (8) | pass (8) |  |
| Without a connection, Chromium | pass (9) | pass (9) |  | pass (9) | pass (9) | pass (9) |  | flaw: touching (9) | pass (9) |  | flaw: touching (9) | pass (9) | pass (9) |
| Archive, WebKit | pass (7) |  | pass (7) |  | pass (7) |  |  | pass (7) |  | pass (7) | flaw: touching (7) | pass (7) |  |
| Archive, Chromium | pass (7) | pass (7) |  | pass (7) | pass (7) | pass (7) |  | flaw: touching (7) | pass (7) |  | flaw: touching (7) | pass (7) | pass (7) |
| Drive, playing, cameras, WebKit | pass (16) |  | pass (16) |  | pass (16) |  |  | pass (16) |  | pass (16) | flaw: touching (16) | pass (17) |  |
| Drive, playing, cameras, Chromium | pass (16) | pass (16) | pass (2) | pass (16) | pass (16) | pass (16) |  | flaw: touching (16) | pass (16) |  | flaw: touching (16) | pass (17) | pass (19) |
| Drives, WebKit | pass (6) |  | pass (6) |  | pass (6) |  |  | pass (6) |  | pass (6) | flaw: touching (6) | pass (6) |  |
| Drives, Chromium | pass (6) | pass (6) |  | pass (6) | pass (6) | pass (6) |  | flaw: touching (6) | pass (6) |  | flaw: touching (6) | pass (6) | pass (6) |
| Status, WebKit | pass (3) |  | pass (3) |  | pass (3) |  |  | pass (3) |  | pass (3) | flaw: touching (3) | pass (3) |  |
| Status, Chromium | pass (3) | pass (3) |  | pass (3) | pass (3) | pass (3) |  | flaw: touching (3) | pass (3) |  | flaw: touching (3) | pass (3) | pass (3) |
| Account, WebKit | pass (2) |  | pass (2) |  | pass (2) |  |  | pass (2) |  | pass (2) | flaw: touching (2) | pass (2) |  |
| Account, Chromium | pass (2) | pass (2) |  | pass (2) | pass (2) | pass (2) |  | flaw: touching (2) | pass (2) |  | flaw: touching (2) | pass (2) | pass (2) |
| Accessibility (axe), Chromium |  |  | pass (10) |  |  |  |  |  |  |  |  |  |  |

### Agents page 5f6413cd4, made-up sessions

| | 320 | 375 | 390 | 414 | 430 | app393 | appland812 | land844 | appland852 | 768 | 1280 | 1440 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PC off, busy or slow, Chromium |  |  | pass (6) |  |  |  |  |  |  |  |  | pass (6) |
| Passkeys, Chromium |  |  | pass (9) |  |  |  |  |  |  |  |  |  |
| Sign-in, WebKit | pass (4) |  | pass (4) |  | pass (4) | pass (4) |  | pass (4) | pass (4) | pass (4) |  | pass (4) |
| Sign-in, Chromium | pass (4) | pass (4) | pass (4) | pass (4) |  | pass (4) | pass (4) |  | pass (4) |  | pass (4) | pass (4) |
| Account, WebKit | pass (2) |  | pass (2) |  | pass (2) | pass (2) |  | pass (2) | pass (2) | pass (2) |  | pass (2) |
| Account, Chromium | pass (2) | pass (2) | pass (2) | pass (2) |  | pass (2) | pass (2) |  | pass (2) |  | pass (2) | pass (2) |
| Sessions, WebKit | pass (5) |  | pass (5) |  | pass (5) | pass (5) |  | pass (5) | pass (5) | pass (5) |  | pass (5) |
| Sessions, Chromium | pass (5) | pass (5) | pass (5) | pass (5) |  | pass (5) | pass (5) |  | pass (5) |  | pass (5) | pass (5) |
| Chat, WebKit | pass (10) |  | pass (10) |  | pass (10) | pass (10) |  | pass (10) | pass (10) | pass (7) |  | pass (7) |
| Chat, Chromium | pass (10) | pass (10) | pass (13) | pass (10) |  | pass (10) | pass (10) |  | pass (10) |  | pass (7) | pass (7) |
| Branches, tests, plans, WebKit | pass (7) |  | pass (7) |  | pass (7) | pass (7) |  | pass (7) | pass (7) | pass (7) |  | pass (7) |
| Branches, tests, plans, Chromium | pass (7) | pass (7) | pass (7) | pass (7) |  | pass (7) | pass (7) |  | pass (7) |  | pass (7) | pass (7) |
| Search, WebKit | pass (3) |  | pass (3) |  | pass (3) | pass (3) |  | pass (3) | pass (3) | pass (3) |  | pass (3) |
| Search, Chromium | pass (3) | pass (3) | pass (3) | pass (3) |  | pass (3) | pass (3) |  | pass (3) |  | pass (3) | pass (3) |

### WhiskersCloud 18adaec00, the next version, made-up drives

| | 320 | 390 | app393 | appland812 | appland852 | 1280 | 1440 |
|---|---|---|---|---|---|---|---|
| Shared link, for a stranger, WebKit |  | pass (13) |  |  | pass (13) | pass (13) |  |
| Shared link, for a stranger, Chromium | pass (13) |  | pass (13) | pass (13) | pass (13) |  | pass (13) |
| Shared links, for the owner, WebKit |  | pass (11) |  |  | pass (11) | pass (11) |  |
| Shared links, for the owner, Chromium | pass (11) |  | pass (11) | flaw: touching (11) | pass (11) |  | pass (11) |
| Video editor, WebKit |  | pass (15) |  |  | pass (15) | pass (15) |  |
| Video editor, Chromium | pass (15) |  | pass (15) | flaw: touching (15) | pass (15) |  | pass (15) |
| Video formats, WebKit |  | pass (12) |  |  | pass (12) | pass (12) |  |
| Video formats, Chromium | pass (12) |  | pass (12) | flaw: touching (12) | pass (12) |  | pass (12) |
| Passkeys, Chromium |  | pass (9) |  |  |  |  |  |
| After an update, WebKit |  | pass (4) |  |  |  |  |  |
| After an update, Chromium |  | pass (4) |  |  |  |  | pass (4) |
| Sign-in, WebKit |  | pass (5) |  |  | pass (5) |  |  |
| Sign-in, Chromium |  |  |  |  |  |  | pass (5) |
| Without a connection, WebKit |  | pass (8) |  |  | pass (8) |  |  |
| Without a connection, Chromium |  |  |  |  |  |  | pass (9) |
| Archive, WebKit |  | pass (7) |  |  | pass (7) |  |  |
| Archive, Chromium |  |  |  |  |  |  | pass (7) |
| Drive, playing, cameras, WebKit |  | pass (16) |  |  | pass (16) |  |  |
| Drive, playing, cameras, Chromium |  |  |  |  |  |  | pass (17) |
| Drives, WebKit |  | pass (6) |  |  | pass (6) |  |  |
| Drives, Chromium |  |  |  |  |  |  | pass (6) |
| Status, WebKit |  | pass (3) |  |  | pass (3) |  |  |
| Status, Chromium |  |  |  |  |  |  | pass (3) |
| Account, WebKit |  | pass (2) |  |  | pass (2) |  |  |
| Account, Chromium |  |  |  |  |  |  | pass (2) |
| Accessibility (axe), Chromium |  | pass (10) |  |  |  |  |  |

### WhiskersCloud a7d5cc45c, the next version with the fixed header, made-up drives

| | 390 | appland812 | appland852 | 768 | 1280 |
|---|---|---|---|---|---|
| Shared links, for the owner, Chromium |  | pass (9) | pass (9) | pass (9) |  |
| Video editor, Chromium |  | pass (13) | pass (13) | pass (13) |  |
| Video formats, Chromium |  | pass (12) | pass (12) | pass (12) |  |
| Sign-in, WebKit |  |  |  | pass (5) |  |
| Sign-in, Chromium | pass (5) | pass (5) |  | pass (5) | pass (5) |
| Without a connection, WebKit |  |  |  | pass (8) |  |
| Without a connection, Chromium |  |  |  | pass (9) |  |
| Archive, WebKit |  |  |  | pass (7) |  |
| Archive, Chromium | pass (7) | pass (7) |  | pass (7) | pass (7) |
| Drive, playing, cameras, WebKit |  |  |  | pass (16) |  |
| Drive, playing, cameras, Chromium |  |  |  | pass (16) |  |
| Drives, WebKit |  |  |  | pass (6) |  |
| Drives, Chromium | pass (6) | pass (6) |  | pass (6) | pass (6) |
| Status, WebKit |  |  |  | pass (3) |  |
| Status, Chromium | pass (3) | pass (3) |  | pass (3) | pass (3) |
| Account, WebKit |  |  |  | pass (2) |  |
| Account, Chromium | pass (2) | pass (2) |  | pass (2) | pass (2) |

### WhiskersCloud d40582d4a, only the line "New version", made-up drives

| | 390 | 768 | 1440 |
|---|---|---|---|
| After an update, WebKit | pass (12) | pass (11) | pass (11) |
| After an update, Chromium | pass (12) | pass (11) | pass (11) |

## Found and fixed

Each was seen again after the fix. "Fixed by" is the first commit in which it was seen fixed.

| | What | Fixed by |
|---|---|---|
| Blocker | Editor: 836 px wide on every phone, so "Create link" and the tab bar were off the screen | `6078187fd` |
| Blocker | A link: "Save video 0 kB" could be pressed before the video existed, and answered with an error | `6078187fd` |
| Blocker | A drive with a long name made its page scroll sideways on computers, the pencil was off the screen | `c6a1a12ae` |
| Blocker | Agents page: a phone held sideways got the desktop layout, a chat couldn't be read | `5f6413cd4` |
| Medium | New format: "Save" without a name showed its message behind the tab bar at 390 | `ecd5407b6` |
| Medium | Editor: the playhead lay over the video on phones | `c6a1a12ae` |
| Medium | Agents page: account button out of the first line at 320, no "has a passkey already", passkeys without names, raw program text in chats | `5f6413cd4` |
| Small | Camera icons drawn as bars, broken picture on a link without a connection, black picture before Play, an arrangement alone in its row | `6078187fd`, `c6a1a12ae` |

## Open

"Next" is `d40582d4a`, not in use yet. `18adaec00` was walked completely; `a7d5cc45c` has two style rules more, for which the affected sizes were walked again; `d40582d4a` only tells of a new version in another way, and that was walked again.

| | What | Where | Next |
|---|---|---|---|
| Medium | The icon of "Drives" sits on the word "Cloud" or touches it from 760 to 788 px, and in the installed app sideways up to 864: 16 px at 768 wide, 12 to 24 px at 812, 2 px at 852 | WhiskersCloud, header | fixed: at least 47 px apart without a notch, and 47 px at 812, 69 px at 852 |
| Medium | After an update the first open still shows the old version, and nothing says so | WhiskersCloud, `sw.js` | a line "New version" with Reload, not at a drive or an editor; works from the update after this one, also on a page that is 15 times slower and after the app was left open |
| Medium | A phone held sideways first shows only the upper half of a video | link, editor | fixed: the header scrolls away, the title is smaller |
| Medium | With an upright shape in the installed app about 250 px are left for the controls | new format | fixed: 338 px |
| Medium | Jobs that never started look like chats, open to "It isn't there anymore." and can count under "Needs you" | agents page | |
| Small | After choosing another format the first one's picture stays until Play | link | fixed, except on an iPhone |
| Small | "Save as a file" breaks over two lines at 390 and 430 | editor | fixed |
| Small | The mute button's label lacks its visible text, the list of events can't be focused, one heading level is skipped | editor, status, new format | fixed, axe-core finds nothing on ten pages |
| Small | A passkey name over 60 characters is cut without a word | both | fixed in WhiskersCloud |
| Small | Sideways, after Save without a name, the field is at the very top and its label is out of sight | new format, only in `18adaec00` | fixed |
| Small | A chat opened while the PC is busy doesn't try again by itself; "Busy" has a green dot; raw backticks on the empty tests page | agents page | |
| Small | No `description` in the page's head | WhiskersCloud | |

## Not proven

- **A real iPhone.** WebKit on Linux can't play Apple's stream format, so these walks prove layout, touch and use there, not Apple's player. That was tried in Chromium with an iPhone's identity, and by GitHub's Safari on a Mac
  and on a simulated iPhone, which both passed.
- Safe areas in WebKit, HEVC, passkeys on the live pages, and anything there that changes something: links, Keep, Delete, Save.
- WhiskersCloud with real drives was seen in one browser on a computer, at 320, 390, 852x393 and 1280, with a mouse and not with a finger.
- The agents page with real sessions at phone width.
- That the header flaw shows on a real iPad or iPhone: it was measured in both engines at 768, and in Chromium with the notch widths of those phones.
- That an iPhone which froze the app tells of a new version when it comes back: hiding and showing was pretended in the page.
- One full WebKit run at 1280 stopped without a trace. The same run then passed in 126 s, and each part passed by itself.

## Again

```
python serve.py CHECKOUT FOLDER                         python serve_agents.py CHECKOUT FOLDER --certificate FOLDER --made-up
python cloud_walk.py OUT webkit 390,app393,1280          python share_walk.py OUT chrome 390,1440          python agents_walk.py OUT webkit 390
python findings.py OUT                                   python matrix.py OUT "Title"
```

"PC off", "busy", "slow" and "update" are for everybody on the same server: run them alone.
