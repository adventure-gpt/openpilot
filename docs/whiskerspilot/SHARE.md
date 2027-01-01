# Links and video formats

In WhiskersCloud, **Share** makes a link to one or several parts of a drive: which seconds, which cameras, in what form, with or without sound. Whoever has the link can
watch in any browser, without an account. The drive can be in the cloud or in the [archive on your PC](ARCHIVE.md).

## Making a link

Press **Share** on a drive, or **New link** on the Share page and pick a drive there.

1. **The part.** Drag the two blue handles on the line, or go to a moment and press **Start here** or **End here**, or type the times. The yellow marks are what happened
   on the drive. Pinch, turn the mouse wheel, or press + and - to look closer; the bar above shows where in the drive you are.
   **Cut out** leaves out what is at the playhead; drag its ends, or press **Bring back** there. **Add part**, farther away, adds another part of the drive. The list below
   the line has all parts, up to 40, and playing goes over what was left out.
   If you didn't come from a moment of the drive, it begins at the first mark, or in the middle, never at 0:00: a drive begins where the car was parked. If a part is within
   the first or last two minutes, the page warns about that.
2. **The format.** Press one, and change cameras, arrangement and size below it if you like. The picture shows it at once.
3. **The sound.** On or off for all of it, or **Mute part** for a piece whose ends can be dragged. The line shows where there is sound. If a drive was recorded without
   sound, it says so.
4. **Result** plays it as a visitor sees it, at once. **Save as a file** is there when the file is made.
5. **Create link**: a title, how long it works (1 day, 1 week, 30 days, 90 days or forever), a password if you want one, whether visitors can save the video, and
   whether they [see where WhiskersPilot was on](#where-whiskerspilot-was-on),
   and whether they [see where the wheel, gas or brake were touched](#where-the-driver-stepped-in).
   **Offer other formats too** lets them choose, for example a small one for a bad connection. **Own cuts** gives one of them other parts of the drive than the first has.

It tells you when the cabin camera or the sound is in it. Undo and redo are there, and what you were doing is still there after a reload. A link shows three hours at most.

On a computer: `Space` play, `←` `→` 1 second, `J` `L` 10 seconds, `I` start, `O` end, `X` cut out, bring back or add, `M` mute a part, `+` `-` closer and farther, `Ctrl+Z` undo.

### When a camera isn't there yet

The 3X sends the small video of the road first, and the full videos of all cameras over Wi-Fi later, or never if it is set to send only the small ones. Until then a format with
several cameras can only show the road. The editor says so under the formats, the missing cameras are striped in the little pictures, also in the player.

A link keeps the cameras that it was made with. When the missing ones arrive, the Share page says it and has a button to **add** them: the address stays, and the video is made
again. Nothing is added by itself, because whoever has the link would suddenly see the cabin. **Edit** can also give a link that was sent another **format**.

### Going to another moment

Drag the line, press on it, or use the arrow keys, `Page Up`, `Page Down`, `Home` and `End`, before the first Play, while it plays and while it is paused. The picture follows the
finger. The button with the small picture in a frame lets the video **float** in a window of its own over other apps, where the browser can do that. That is something else than the
arrangement **Picture in picture**, which puts small cameras on a large one inside the video.

### Where WhiskersPilot was on

The line below a link's video is thicker and cyan where WhiskersPilot was engaged, bright up to where the video is and dimmer after that. Below it stands for how long it was on, and
next to the time whether it is on at that moment. The mouse, or a finger that drags, shows the same for the place that it is at, and screen readers are told too. Where
a part of the drive has no log, the line is striped and it says **Not recorded**, not off. **Result** in the editor shows it as well.

It is on for every link, also for those that were sent before there was this. **They see where WhiskersPilot was on**, in the editor and under **Edit**, turns it off for a link. It is
not in the video itself: a saved file, the small floating window, and the full screen of an iPhone, which is Apple's own player, don't have it.

### Where the driver stepped in

**They see where the wheel, gas or brake were touched while it was on** is off unless you turn it on, when you make a link or later. Then small marks stand above the line of the
link's video: an amber arrow pointing the way the wheel was nudged, a green wedge where the gas was pressed, a red square where the brake was. Below the line it counts them. At
such a moment a small see-through label at the top of the picture says it (**Wheel nudge left**, **Wheel nudge right**, **Gas**, **Brake**), and so does the word beside the time. So the video says how much of the driving WhiskersPilot did by itself.

Only touches while WhiskersPilot was on count: with it off, the driver drives anyway. The brake that switches it off counts, as does another press within 0.7 seconds after, and
of that press two seconds are shown. A foot that was already on the gas when it was switched on doesn't count. Presses of the same kind less than a second apart are one.
The marks and labels are not in the video itself: a saved file, the floating window and an iPhone's own full screen don't have them.
Left and right are the sign of `steeringTorque` while the wheel is pressed; positive is left, as openpilot takes it for a lane change.

## Looking after links

The Share page lists them: what each shows, until when, and how often it was opened. **Edit** sets another title, time, password or format, and what visitors may see and save.
**Change the part, cameras or sound** there opens the editor on the link, with its parts, muted places, formats and settings; **Save changes** makes the video again at the same
address. Whoever has the link sees the new one. While its drive is deleted from the cloud, only the settings can be changed. **End link** stops a link at once, also for who is
watching right now. An ended link can't be brought back; make a new one.

| | From the cloud | From the archive |
|---|---|---|
| Plays | always | while your PC is on; otherwise the page says that it isn't available right now |
| Its video | is made once and stays on the server, up to the end of the link | stays on your PC |
| If the drive is deleted | the link goes on, once its video is finished | the link stops working |

A new link can be watched right away. It can be saved once all of its video is made, and until then the page says how far it is. The picture that chats show for a link is
from the middle of the video. They keep it, also when the link has ended.

## Video formats

**Share, Video formats** has five to begin with: Standard, All cameras, Upright for phones, Small file and Best quality. Edit, duplicate or delete them, or make your own:

- cameras, and which one is the main one; one camera, picture in picture (small ones on a large one), side by side, stacked, or a large one above
- shape and size, up to 1920 x 1200; cut off the edges or show the whole picture
- steady quality or a fixed data rate; 20, 10 or 5 pictures a second; H.264, which plays everywhere, or HEVC, which is smaller but doesn't play in every browser
- with or without sound

The preview shows your own drive in it, the newest one that has every camera. A real sample of three seconds then plays in the same place, without sound, and says how large the
file gets. A format can't be saved with something that doesn't work.

The formats are in the player next to One camera, Picture in picture, Side by side and Grid, not among the qualities; under **Save video**, in the editor and behind links, for the cloud's drives and for the archive's. The one that is
**Used first** is where the editor begins, also for a drive whose editor was open before: the part and the muting that you chose there stay, and another format that you chose
there stays until you change which one is used first. Changing a format doesn't change the links that were made with it.

## Who sees what

- The address has 128 random bits. It is in no list, and search engines are told to stay away. Whoever gets it from somebody else can watch too, unless there is a password.
- Behind a link there is only its own video. No other second, camera or drive can be asked for, and nothing shows the drive's name, the place, the date or whose it is.
- Where WhiskersPilot was on is told in the video's own time and only for the parts that it shows, or not at all if you turn that off. The driver's touches are told the same way, and only if you turn them on.
- Muted parts, what was cut out, and cameras that were left out aren't in the file at all. A video without sound has no sound track.
- A wrong, an ended and an expired address all get the same answer.
- Passwords are stored as salted scrypt hashes. Wrong ones have to wait, as on the sign-in page.
- What is in the picture stays in the picture: street signs, faces, license plates.

## Why another format is there at once

Until 2026-12-29 the server made every video anew for every format, and an arrangement of three cameras took it more than twice as long as watching it. Now nothing is made
that is there already:

- **In the player and the editor** the cameras play by themselves, and the browser puts them where the format wants them. Changing the format, a camera or a cut asks the server
  for nothing new.
- **A format of one camera at 1280 wide** (Standard), or 640 for Wide and Cabin, is what the compressed copies already are. Its pieces are copied out of them. Only the
  pictures from the start of a part to the next keyframe, at most three seconds, are made anew, as nothing from before the start may be in the video. All copies of the server
  have the same headers, and what is made anew gets them too; if another ffmpeg made the copies and that doesn't work, everything is made as before.
- **A link with several cameras** plays each camera that way until its own video is made, which goes on in the background for **Save video**. Not if the format cuts off more than
  the rim of a camera's picture, as Upright for phones does: then a visitor could see what the format hides, so that one still has to be made first.
- **What is only copied doesn't wait** behind what is encoded: with a large file being made in the background, a piece of a camera took up to 9 seconds, now under one.
- **Pieces are kept** and begin at the same places in every video of a drive, so that moving a cut makes one piece anew.

Still made anew: other sizes (Best quality, Small file), HEVC, 10 or 5 pictures a second, a fixed data rate, a much lower quality, and files with several cameras.

## How it works

- `cut.py` makes every video that is put together: the player's formats, the editor's result and links use the same code. It reads the recordings and copies that are there
  already, and makes pieces of three seconds that `media.py` joins. A piece is made once and kept for a while.
- On the server the pieces are made by `whiskers-cloud-encode`, which has no network. For the archive the PC makes them, and the cloud passes them on.
- `formats.py` keeps the formats in `formats.json`, `shares.py` the links in `shares.json` and their videos in `shares/`. All three are new files beside the existing
  ones. An older version of the program ignores them, so `rollback` works, and links work again after the next `deploy`. What the links take counts as used room, and
  the clean-up doesn't touch it; the Status page shows it as **Behind links**.
- Where WhiskersPilot was on comes from `selfdriveState.enabled` in the drive's small logs, ten times a second, as in the player (`story.py`). `Stories.engaged()` turns it into the
  time of the video. The touches are `steeringPressed`, `gasPressed` and `brakePressed` of `carState` in the same logs (`story.touched()` says which count). The link keeps it in `shares.json`, as its drive may be deleted before it ends. For the archive the PC says it.
- The page of a link asks for its scripts under an address with the version in it (`/fresh/<version>/feed.js`). Under their plain names the app's service worker would answer
  whoever has the app installed, with the scripts of the version that the app has.
- In the browser: `kit.js` and `feed.js` are shared by the app and the visitor's page, `formats.js`, `editor.js` and `links.js` are the owner's, `share.html` and `share.js` the visitor's.

## How it was checked

`test_cloud_cut.py` and `test_cloud_share.py` film drives in which every picture has its camera and number in it, and read them again from the finished videos: exact beginnings
and ends, also across minutes, the right cameras in the right places, silence where it was muted. The second one asks as a stranger does: ended, expired, locked and guessed
links, other pieces and cameras, single cameras of an arrangement, what an answer gives away, restarts, a deleted drive, cameras that come later, another format for a link that was sent, and the PC going off and
coming back.

`cloud_shots.py out/ sharing` goes through all of it in Chrome: making, changing, duplicating, deleting and choosing a format, its sample, which one is used first, a drive with
only the road and its link before and after the other cameras come, going to other moments by finger, mouse and keys, the floating window, the editor for a drive of the cloud and one of the archive, dragging with a finger, muting, cutting out and bringing back, a format with cuts of its own,
the result, the link without an account, without a connection and with the PC off, and ending it. As phones of 320 to 430 pixels, held sideways, and as windows of 1280 to
1920. `cloud_safari.py` opens two links, the editor and the formats in Safari on a Mac and on a simulated iPhone, plays the result and a sample, and goes to other moments. Both run on GitHub in minutes, without openpilot's build:

```
gh workflow run cloud-safari.yml --ref <branch> -f safari=false                 # the walk in Chrome, all parts at once
gh workflow run cloud-safari.yml --ref <branch> -f links=true -f chrome='[]'    # only Safari, only the links and the editor
```

The way back was tried with one folder of data: the version before links existed, this one, the one before again, and this one again. The old one plays the drives and leaves
the links alone, and after the return the same link plays.

**Not seen yet:** the floating window on a real iPhone, above all in the app on the Home Screen. All videos in these checks are made up.
