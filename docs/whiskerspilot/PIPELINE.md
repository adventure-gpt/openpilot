# The pipeline

Real drives go in; facts, learned drives, checked branches and a list of what to fix come out. It runs on Bryan's PC and on the Oracle server, without
GitHub Actions, WSL or a graphics card. Code: `openpilot/tools/whiskers/pipeline/`. Below, `pipeline` stands for:

```
python -m openpilot.tools.whiskers.pipeline
```

Needs only Python 3.12, `ssh` and `uv` on the PC. What it makes is in `~/whiskers-lab/pipeline`, never in the repository.

## Drives

`pipeline update` does everything below for what is new. `pipeline install` runs that every 30 minutes; `uninstall` stops it.

1. **Signals** (`signals.py`): each minute's log becomes about 160 KB, ten values a second of the car, the driving model, the plan, radar, GPS, network and
   health, plus settings, modes, alerts and notes. It is read where the logs are, on the server or on the parked 3X, so the slow Wi-Fi carries little.
   Works with full and short logs, with any setting, and doesn't need a research mode.
2. **Facts** (`facts.py`): numbers for each minute and events: stops and rolled stops, gaps, closing in, curves with their sideways acceleration and inside
   margin, crossed lines, take-overs, too slow, hard braking, warnings, changed settings, late models, holes. After a detector changes, every drive is looked
   at again in seconds, also when its recording is long gone.
3. **Store** (`store.py`): one SQLite file, `drives.db`. `pipeline drives`, `events KIND`, `query "select ..."`, each with `--csv` or `--json`.
4. **Archive** (`archive.py`), below. 5. **Common drives** (`habits.py`), below.

`pipeline dashboard` writes one local page about all of it.

**Privacy.** Coordinates are in `drives.db` and the archive only. SQLite itself answers null for them unless `--places` is given, whatever the query calls the
column. The VIN and account names are never read from the logs. `pipeline guard` looks for positions near real drives, place names, a VIN or an IMEI in
what a branch adds, and an agent's branch isn't pushed if it finds any.

## The archive on the 2 TB disk

```
pipeline archive init E:\WhiskersArchive     once, with the disk's own letter
pipeline archive run                         or wait for the scheduled update
```

- Every log, all cameras that were recorded, of every drive. Logs first, then the small video, then the HD and small copies that WhiskersCloud made, then the
  full video; the newest drives first in each. `archive copies` makes such copies here for what the server never saw.
- **To watch it from anywhere**, in WhiskersCloud's Archive tab, while this PC is on: [ARCHIVE.md](ARCHIVE.md).
- Only one run at a time writes to it.
- From the server first, which is fast, then from the parked 3X what only that has. Each file's SHA-256 is compared with the original's.
- It refuses the system's disk, a disk under 500 GB and a folder in the repository. If the disk isn't connected it does nothing: it never makes the folder on C:.
- Nothing is ever deleted on the 3X or the server.
- A drive takes about 257 MB a minute with everything (measured on 267 minutes): 216 MB full-size video, 27 MB HD and small copies, 14 MB logs and small video.
- A copy that breaks off keeps every file that had arrived whole. The scheduled update copies for at most an hour, and not while the game runs.
- On the 3X every copy ends within seconds when the car is started or its battery falls below 11.9 V.
- The 3X's Wi-Fi can be very slow (14 to 18 kB/s was seen), and then full video from it takes days.

### When it gets full

**Nothing is deleted until somebody turns that on** with `archive make-room`. Until then the last 60 GB are for logs and small video only: new full-size video isn't copied into them,
and logs still come, down to 5 GB. Health says so beforehand, when there is room for less than 20 hours of driving.

After `make-room` the oldest full-size videos make room by themselves, during the scheduled update:

- **Only for what the archive itself has grown.** What other files take on the disk at the moment of `make-room` is theirs. If they take more later, no drive is deleted for it:
  new full-size video isn't copied anymore, and Health says how much the others take. `make-room` once more accepts that, and the archive makes do with the rest.
- **60 GB are for logs and small video only**, about seven weeks of them at 75 minutes a day. When the archive grows into that room, the oldest full-size videos
  are deleted first, until 20 GB more than that are free. Other programs can still fill that room: a disk has no way to keep them out.
- **Order:** the oldest first. A minute in which something happened (a stop, hard braking, taking over), or of a labeled drive, stays 60 days longer than a plain one.
- **Over cellular too (the operator, 2026-12-30: "the cell service should be usable for uploads"):** the half-hourly run copies what is only on the 3X (full-size video and
  full logs, about 14 GB for an hour of driving) over Wi-Fi or the 3X's SIM card, whichever it is on. A plain `pipeline archive run` still waits for Wi-Fi, and
  `--cellular` lifts that. A full 3X deletes its oldest recordings, also those that weren't copied, so its oldest drives are copied first.
- **If the runs stop:** Health says so when this PC hasn't looked for new drives for 3 hours. After `pipeline install`, start the task once and read
  `whiskers-lab\pipeline\update.log`: the task's own result says nothing about a Python that is gone.
- **Never deleted:** logs, small video, HD copies, bookmarked minutes, drives that are kept in WhiskersCloud or on the 3X, drives that the pipeline hasn't looked at,
  anything of the last 14 days, and every file that the archive didn't write itself.
- If it doesn't know which drives are kept, because the server never answered, nothing is deleted.
- If nothing is left that may go, new full-size video isn't copied anymore, and logs still are, down to 5 GB.
- What went is listed in `pruned.json` and isn't fetched again, unless somebody keeps the drive and the server or the 3X still has it. `room.json` has the count.

At 75 minutes a day the disk is full after about 90 days, if nothing else is on it. From then on, with `make-room`, the logs, small videos and copies of all drives stay, 1.1 TB a year, so the time for which there is
full-size video gets shorter: after about a year and a half only the last two weeks would fit, and Health says so.

**Health** says how it is: in WhiskersCloud under Status, on the 3X's Health page under Copies, in `pipeline archive status` and on the dashboard. It warns when the archive is
full or will be soon, when something else fills the disk, and when nothing was copied for a day.

```
pipeline archive keep-all        never delete anything by itself. That is how it starts
pipeline archive make-room       the oldest full-size videos make room, but not for what others put on the disk from now on
pipeline archive prune           which videos would go to have 200 GB free (--free-gb). --really deletes them, also those of the last 14 days
```

### The scheduled update

`pipeline install` makes the Windows task *WhiskersPilot pipeline*, every 30 minutes. Like the archive's service it runs from the copy in `%LOCALAPPDATA%\WhiskersPilot\archive`,
whatever is checked out, so run `install` again after a change. Its last run: `~/whiskers-lab/pipeline/update.log`.

## Common drives

It learns the drives that come back, from GPS and speed, with or without a destination. Each new drive adds to it.

```
pipeline habits [--places]          places, ways, how often, which days, around when
pipeline place Work 2               a name for place 2
pipeline label 00000007 robin     who drove. Only a person can say it
pipeline habits --driver robin    the drives labeled as theirs
pipeline style robin              how they brake and take curves, once there are 3 drives and 8 examples
pipeline next                       where one probably goes from here, now
pipeline spots                      where the same thing goes wrong on several drives
```

- A trip ends when the car stands for five minutes or is turned off. Ends within 250 m are the same place; ways are the same if 85% of each is within 150 m.
- "Seen once", "seen again", then "common": three times, on at least two days.
- A drive that isn't here from start to end teaches no place, and is read again when the rest arrives.
- **It never guesses who drives.** The car has no way to know. Without a label a drive counts as "not labeled".
- Learned drives stay when recordings are removed.

**A driver can be private:** `pipeline private robin` leaves their drives out of every list and file that isn't asked for by their name. `--no` takes it back.

**The roads themselves**, with their stops, curves, speeds and rough spots: `pipeline twin`, `twin routes`, `twin page`. [ROAD-MEMORY.md](ROAD-MEMORY.md).

**On the 3X.** Prefer Roads You Really Take (`WhiskersUsualRoutes`, off) learns the same thing there, from when it is turned on. `pipeline device FILE` writes everything
learned here in its format, `routes.json` in `/data/media/0/realdata_usual`, so that it knows the earlier drives too. Do it while parked, and only with the setting on.
Named places that were driven to three times then also appear among the recent destinations. Nothing installs that file by itself: it says where the car goes.

## Checks

`matrix.toml` lists every check, what it proves, where it runs and which files need it. `pipeline gate` runs those the branch's changes need:

- `pc`: light, also while the game runs.
- `oracle`: builds the pushed branch on the server (`ci_host.sh`, limited to two processors and 8 GB so that WhiskersCloud isn't disturbed) and runs the Linux tests.
- `wsl` and `car`: **waiting**, never passed. Heavy simulations and drives are started by a person.

Evidence is in `evidence/<branch>/<commit>`. A failure is compared with the last result of `whiskerspilot`, so that old failures aren't blamed on the branch. A gate
never merges, deploys or updates the 3X.

## Agents

```
pipeline task new slower-curve "Slow down for the curve at the spot in evidence" --accept "sim_drive curves stays under 2.5 m/s2" --evidence "00000007 18:28"
pipeline task run slower-curve --budget 10
```

Worktree and branch, implement, push the branch, gate, up to two repairs, review by an agent that can only read, report. Interrupted runs go on where they were.
Each agent is told `LESSONS.md` first: add a line when a mistake happens twice. It costs money, so nothing starts a task by itself; `--budget` limits one task and all
tasks together stop at 40 dollars a day. The implementing agent runs with full permissions on the PC: the limits on pushing are in its instructions and in
the pipeline's own push, not in a sandbox.

## All agents on one page

```
pipeline ops          http://127.0.0.1:8377, until it is stopped. With --port N only this page, for trying something out
```

Every Claude session of this computer (background jobs, the desktop app, helpers) and DeepSeek's (DSH): what each is doing, its steps, a rough time left, its branch, and its
conversation, live. Pages for branches, tests with their logs, and plans. The field on top filters the page; Enter searches conversations, plans, branches, tests and logs.
DSH's own page is linked, not read: it asks for a sign-in, and its session files say the same.

- **Only this project**: Claude's sessions from the folders WhiskersPilot and WhiskersPilot-anything, and the DSH sessions named in `~/.config/whiskerspilot/agents-page.json`
  (`{"dsh": ["id"]}`; DSH keeps all in one folder). **All projects** adds the rest in a part of its own, for this tab; nothing there counts as "Needs you" or as working.
  Plans and the search follow the same button.
- **Needs you** is a question or a failure of the last two days, by the time of the last message: Claude changes the files of old conversations, so their dates mean nothing.
  Older ones are under Earlier as "Never answered". A **usage limit** has its own part and the time it resets: there is nothing to decide, but nothing goes on by itself either.
- **Waiting** is a session that waits for its own command or alarm. "Failed" also means that a job says it works but its process is gone.
- **A conversation opens at its newest message**, in the order of time, and follows. Reading further up, nothing moves; a button counts what is new. Tool steps are folded.
  What the programs write for the model, such as a finished background task or a message from another session, is one plain line with the text below it.
- **It only reads.** No button changes anything, and the server answers nothing but GET.
- **An open tab renews itself** when the page's files change, and keeps the conversation open. When the program itself (`ops/*.py`) changed, start it again. What runs with Windows is a copy:
  `pipeline ops start-with-windows` again renews that, its web files included.
- **Time left** is the pace of the finished steps times what is left, from three finished steps on. Otherwise it says that it doesn't know.
- `test_ops_page.py` plays all of this in a real browser with made-up sessions. The build server has no browser, so run it on the PC after a change; its first lines say how.
- **Secrets.** Only named fields leave the files, so the programs' own sign-ins never do, nor does the model's thinking. Keys and passwords are masked by pattern. What a person
  typed next to a word like "password", or as a message of its own, is masked wherever it appears again, also in commands and in the search. Until a conversation was looked
  through for that, only its name is shown. After a start with gigabytes of new conversations that takes a minute or two.
  This can't be perfect: a password typed as ordinary words without saying so stays visible.
- **On the computer** it listens on 127.0.0.1 and refuses requests from other websites.

### On a phone

```
pipeline ops password --from-cloud     the email and password of WhiskersCloud. Without --from-cloud it asks for others
pipeline ops public-on                 https://this-computer.your-tailnet.ts.net:8443, through Tailscale Funnel. public-off ends it
pipeline ops start-with-windows        keeps the page running while somebody is signed in to Windows. not-with-windows ends that
pipeline ops status                    who can sign in, what runs, whether it answers from the internet, and what went wrong lately
pipeline ops sign-out                  everybody, everywhere
```

Open the address, sign in, then Share, Add to Home Screen. It works while this computer is on; otherwise the app opens and says so.

- **A second program**, the door (`ops/public.py`, port 8378), stands behind the public port. The page of the computer (8377) and whatever else the computer serves stay where they were:
  port 443 of the same name may lead to DSH, and that must stay without Funnel.
- **Signing in** is WhiskersCloud's code (`cloud/account.py`): password by scrypt, guessing slowed down, passkeys, sessions of 30 days that end after a week unused. `--from-cloud`
  copies the hash once; a new password there has to be taken over again. Passkeys belong to one address, so WhiskersCloud's don't work here: add one under Account.
- **However the phone is held** the messages have the screen: a chat's head is one bar, More shows the question, the details and the search in it. On its side, everything
  of the list's head is in one line.
- **Passkeys** can be renamed and show when they were last used. Adding, renaming and removing one needs a sign-in of the last ten minutes.
- **Without signing in** there is only the look of the page. HTTPS ends on this computer, so nobody in between can read along, Tailscale included.
- **Only this project** gets out, also when somebody asks for a session by its id. `"public_all": true` in `agents-page.json` adds the other projects.
- **It only reads.** What can be changed from outside is the sign-in itself: passkeys and signing out.
- **The phone keeps** the page's own files for the time without a connection, never what is in the sessions.
- **It answers while the computer is overloaded.** The door keeps the page's files and the last list in memory and never waits for the program that reads the sessions (port 8377).
  If that one falls behind, the phone shows the last list with its time and says that the PC is very busy.
- **It starts again by itself.** `ops/keeper.py` looks at both every five seconds: what ended starts at once, what doesn't answer after 40 seconds (the reader: three minutes).
  Every five minutes it asks for the page from the internet, as a phone without Tailscale would, and turns the Funnel of 8443 on again if it is gone. It never touches another
  port. If the keeper itself ends, Windows starts it within a minute. It needs no Claude session and no worktree: it runs from `%LOCALAPPDATA%\WhiskersPilot\agents`.
- **What happened** is under Account, Connection, in `pipeline ops status`, and in `~/whiskers-lab/pipeline/agents-page.log`. `/health` tells everybody "ok" and nothing else.
- **What it can't help**: the computer is off, asleep or without internet, nobody is signed in to Windows, or Tailscale is off.
- **Why port 8443 and not 443.** 443 of this name may be DSH's private page. Behind WhiskersCloud's address both pages would share one origin, so their sign-ins and passkeys
  would no longer be separate, and that server could read the conversations. In a network that blocks 8443, turn on Tailscale on the phone: the same address then works through it.
- **The first version** often couldn't be reached. Its Windows task had the usual priority 7, which also means the last place for the disk and for memory: under load Windows took its
  memory away, and every request, the sign-in page too, waited in one line behind the list of sessions. The old launcher only looked whether the port was open.
- The password that somebody signs in with is hidden wherever it was once typed into a conversation, until the page is started again.
- `test_ops_public.py` tries to get around all this, `test_ops_keeper.py` ends and freezes the programs. `test_ops_phone.py` plays a phone in Chromium and in WebKit, which is Safari's engine but not an iPhone.

## Scores, tickets and trials

[Dream Drive](DREAM-DRIVE.md) builds on all of this: `pipeline dream run` scores every drive, opens tickets with video, and tries fixes on the recorded roads.

## Looking for trouble first

`python -m openpilot.tools.whiskers.pipeline hunt ...` looks for what would bother the driver before the driver has to say it.

| Command | What it does |
|---|---|
| `hunt drives` | What the screen and the speaker said in drives that came in since the last look, and how often at the start of a drive. The same notice at every start is a nag |
| `hunt settings` | Which features have been driven with for 25 km and may lose the word "New" in Settings (`untried` in `whiskers/features.py`) |
| `hunt start` | Starts the next simulations of `pipeline/hunt.toml` on GitHub, for the version in the car and the next one. Two at a time, nothing twice. Both drive with the settings that the car has: they are read from the parked 3X, and what differs from a version's defaults is passed on, with reports of the car's own radar. A setting that is changed in the car means driving again |
| `hunt collect`, `hunt report` | Fetches them, and says what the next version makes worse, what both do badly, and what it mends |

The simulator's "pass" means that nothing was hit. The report also reads how it would have felt: braking that is left when the car stands (heads nod above
1.0 m/s²), uneven braking, hard braking, sideways force in bends, distance to the line. The roads are generated ones, because GitHub is public: they show a
difference between two versions, not how the car drives. Results and the list of findings are in `whiskers-lab/pipeline/hunt`.

## What to improve

`pipeline backlog` ranks what WhiskersPilot itself did badly, with moments to look at. `pipeline compare SETTING KIND` counts something for each kilometer with a setting one
way and the other, also when it changed during a drive. Roads and weather differ between the two, so a difference is a reason to test, not proof.
`chance_of_nothing` near 1 means there is nothing to see yet.
