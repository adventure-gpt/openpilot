# Links and video formats

In WhiskersCloud, **Share** makes a link to a part of a drive: which seconds, which cameras, in what form, with or without sound. Whoever has the link can
watch in any browser, without an account. The drive can be in the cloud or in the [archive on your PC](ARCHIVE.md).

## Making a link

Press **Share** on a drive, or **New link** on the Share page and pick a drive there.

1. **The part.** Drag the two blue handles on the line, or go to a moment and press **Start here** or **End here**, or type the times. The yellow marks are what happened
   on the drive. Pinch, turn the mouse wheel, or press + and - to look closer; the bar above shows where in the drive you are.
2. **The format.** Press one, and change cameras, arrangement and size below it if you like. The picture shows it at once.
3. **The sound.** On or off for all of it, or **Mute part** for a piece whose ends can be dragged. The line shows where there is sound. If a drive was recorded without
   sound, it says so.
4. **Result** plays the finished video, the same file that a visitor gets. **Save as a file** keeps it.
5. **Create link**: a title, how long it works (1 day, 1 week, 30 days, 90 days or forever), a password if you want one, and whether visitors can save the video.
   **Offer other formats too** lets them choose, for example a small one for a bad connection.

It tells you when the cabin camera or the sound is in it. Undo and redo are there, and what you were doing is still there after a reload. A link shows three hours at most.

On a computer: `Space` play, `←` `→` 1 second, `J` `L` 10 seconds, `I` start, `O` end, `M` mute a part, `+` `-` closer and farther, `Ctrl+Z` undo.

## Looking after links

The Share page lists them: what each shows, until when, and how often it was opened. **Change** sets another title, time or password. **End link** stops it at once, also for
who is watching right now. An ended link can't be brought back; make a new one.

| | From the cloud | From the archive |
|---|---|---|
| Plays | always | while your PC is on; otherwise the page says that it isn't available right now |
| Its video | is made once and stays on the server, up to the end of the link | stays on your PC |
| If the drive is deleted | the link goes on, once its video is finished | the link stops working |

A new link can be watched right away. It can be saved once all of its video is made, and until then the page says how far it is.

## Video formats

**Share, Video formats** has five to begin with: Standard, All cameras, Upright for phones, Small file and Best quality. Edit, duplicate or delete them, or make your own:

- cameras, and which one is the main one; one camera, small ones on a large one, side by side, stacked, or a large one above
- shape and size, up to 1920 x 1200; cut off the edges or show the whole picture
- steady quality or a fixed data rate; 20, 10 or 5 pictures a second; H.264, which plays everywhere, or HEVC, which is smaller but doesn't play in every browser
- with or without sound

The preview shows your own drive in it. Underneath, a real sample of three seconds says how large the file gets. A format can't be saved with something that doesn't work.

The formats are in the player's quality menu, under **Save video**, in the editor and behind links, for the cloud's drives and for the archive's. The one that is
**Used first** is where the editor begins. Changing a format doesn't change the links that were made with it.

## Who sees what

- The address has 128 random bits. It is in no list, and search engines are told to stay away. Whoever gets it from somebody else can watch too, unless there is a password.
- Behind a link there is only its own video. No other second, camera or drive can be asked for, and nothing shows the drive's name, the place, the date or whose it is.
- Muted parts and cameras that were left out aren't in the file at all. A video without sound has no sound track.
- A wrong, an ended and an expired address all get the same answer.
- Passwords are stored as salted scrypt hashes. Wrong ones have to wait, as on the sign-in page.
- What is in the picture stays in the picture: street signs, faces, license plates.

## How it works

- `cut.py` makes every video that is put together: the player's formats, the editor's result and links use the same code. It reads the recordings and copies that are there
  already, and makes pieces of three seconds that `media.py` joins. A piece is made once and kept for a while.
- On the server the pieces are made by `whiskers-cloud-encode`, which has no network. For the archive the PC makes them, and the cloud passes them on.
- `formats.py` keeps the formats in `formats.json`, `shares.py` the links in `shares.json` and their videos in `shares/`. All three are new files beside the existing
  ones. An older version of the program ignores them, so `rollback` works, and links work again after the next `deploy`. What the links take counts as used room, and
  the clean-up doesn't touch it; the Status page shows it as **Behind links**.
- In the browser: `kit.js` and `feed.js` are shared by the app and the visitor's page, `formats.js`, `editor.js` and `links.js` are the owner's, `share.html` and `share.js` the visitor's.

## How it was checked

`test_cloud_cut.py` and `test_cloud_share.py` film drives in which every picture has its camera and number in it, and read them again from the finished videos: exact beginnings
and ends, also across minutes, the right cameras in the right places, silence where it was muted. The second one asks as a stranger does: ended, expired, locked and guessed
links, other pieces and cameras, what an answer gives away, restarts, a deleted drive, and the PC going off and coming back.

`cloud_shots.py out/ sharing` goes through all of it in Chrome: a new format, the editor for a drive of the cloud and one of the archive, dragging with a finger, muting,
the result, the link without an account, without a connection and with the PC off, and ending it. As phones of 320 to 430 pixels, held sideways, and as windows of 1280 to
1920. `cloud_safari.py` opens two links, the editor and the formats in Safari on a Mac and on a simulated iPhone. Both run on GitHub in minutes, without openpilot's build:

```
gh workflow run cloud-safari.yml --ref <branch> -f safari=false                 # the walk in Chrome, all parts at once
gh workflow run cloud-safari.yml --ref <branch> -f links=true -f chrome='[]'    # only Safari, only the links and the editor
```

The way back was tried with one folder of data: the version before links existed, this one, the one before again, and this one again. The old one plays the drives and leaves
the links alone, and after the return the same link plays.

**Not seen yet:** a real iPhone, a link opened by somebody else on the internet, and a link to a real drive. All videos here are made up.
