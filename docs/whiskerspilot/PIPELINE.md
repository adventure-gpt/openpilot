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

- Every log, all cameras that were recorded, of every drive. Logs first, then the small video, then the full one; the newest drives first in each.
- From the server first, which is fast, then from the parked 3X what only that has. Each file's SHA-256 is compared with the original's.
- It refuses the system's disk, a disk under 500 GB and a folder in the repository. If the disk isn't connected it does nothing: it never makes the folder on C:.
- It stops with 60 GB left. `archive prune` shows which full-size video could go, oldest first, and `--really` removes it. Logs, small video, labeled drives and
  minutes in which something happened always stay. Nothing is ever deleted on the 3X or the server.
- A drive takes about 0.23 GB a minute (measured on a 28 minute drive), so 1.9 TB is about 140 hours of full video, and practically endless logs.
- A copy that breaks off keeps every file that had arrived whole. The scheduled update copies for at most an hour, and not while the game runs.
- On the 3X every copy ends within seconds when the car is started or its battery falls below 11.9 V.
- The 3X's Wi-Fi can be very slow (14 to 18 kB/s was seen), and then full video from it takes days.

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

### Improvements

The page Improvements shows what got better in plain words, what comes next and what is being worked on, with short clips and pictures. Each says on the picture itself what it is,
**REAL DRIVE** or **SIM**, and pictures of the screen say SCREEN. An improvement without a picture shows its numbers and says so.

**Where each improvement is, nobody types in.** `ops/progress.py` looks every two minutes, as long as the page's program runs, and writes `whiskers-lab/improvements/state.json`:

- The version in the car is the last `INSTALLED <commit>` line of the release's log, `whiskers-lab/release/MATRIX.md`. Its history of versions, with every change of each, comes from there and from git.
- The next version is the one that the log names since then, that is built on the car's and has most of the other commits named there in it.
- An improvement names only the commits it came with. In the car's version: in your car. In the next one: next. In neither: being tested. None: not solved. `where` makes three exceptions:
  `cloud` goes by WhiskersCloud's version (from its handoff), `pc` is live once it is written, `later` is planned.
- Branches with work in neither version, the tests on GitHub, the hunt's lists of faults and the switches of `release/settings/apply.sh` are read too. All of it goes through the redaction.
- When a source can't be read, or the last look is over 20 minutes old, the page says so on top. Without a state it claims of nothing that it is in the car.

Written by hand are only the words and the clips:

    python openpilot/tools/whiskers/pipeline/improvement_clips.py        makes the clips and the list from whiskers-lab/improvements/recipe.json

- The clips show real places. They, the recipe and the list stay in `whiskers-lab/improvements` and never go into the repository. From outside they are only for who is signed in.
- `compare` puts two or three runs into one film: they begin at the same place and run at the same time, each with its speed, how far it is to the line and how it ends, and below the speeds
  along the road. On a recorded road it shows the drive itself and versions in the closed loop: these see the recorded pictures in another order and at another pace, so other cars are where they
  were that day. On a drawn road it shows WhiskersSim's films. The others are `real`, `loop`, `film` and `picture`.
- A film names the version it was made with, and the page says beside it whether that is the car's, an older or a newer one.
- Nothing of a clip is loaded before its button is pressed, and the list of sessions doesn't know of the page. Changed words show within a minute, without `start-with-windows`; a clip that is
  already made isn't made again.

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
- **A game doesn't stop it.** Nobody waits for a new list, on the computer neither: whoever asks gets the last one while a new one is made. One look at the folders serves all
  sessions (it was one per session until 2026-12-29: seconds instead of 0.3). The door runs at the game's own high priority, for next to no work; the reader above other programs
  but below the game. One request that gets lost changes nothing on the page, and a chat that takes long doesn't hold up the list.
- **It starts again by itself.** `ops/keeper.py` looks at both every five seconds: what ended starts at once, what doesn't answer after 40 seconds (the reader: three minutes).
  Every five minutes it asks for the page from the internet, as a phone without Tailscale would (twice before it says that something is wrong), and turns the Funnel of 8443 on again if it is gone. It never touches another
  port. If the keeper itself ends, Windows starts it within a minute. It needs no Claude session and no worktree: it runs from `%LOCALAPPDATA%\WhiskersPilot\agents`.
- **What happened** is under Account, Connection, in `pipeline ops status`, and in `~/whiskers-lab/pipeline/agents-page.log`. `/health` tells everybody "ok" and nothing else.
- **What it can't help**: the computer is off, asleep or without internet, nobody is signed in to Windows, or Tailscale is off.
- **Why port 8443 and not 443.** 443 of this name may be DSH's private page. Behind WhiskersCloud's address both pages would share one origin, so their sign-ins and passkeys
  would no longer be separate, and that server could read the conversations. In a network that blocks 8443, turn on Tailscale on the phone: the same address then works through it.
- **The first version** often couldn't be reached. Its Windows task had the usual priority 7, which also means the last place for the disk and for memory: under load Windows took its
  memory away, and every request, the sign-in page too, waited in one line behind the list of sessions. The old launcher only looked whether the port was open.
- The password that somebody signs in with is hidden wherever it was once typed into a conversation, until the page is started again.
- `test_ops_public.py` tries to get around all this, `test_ops_keeper.py` ends and freezes the programs. `test_ops_phone.py` plays a phone in Chromium and in WebKit, which is Safari's engine but not an iPhone.

## What to improve

`pipeline backlog` ranks what WhiskersPilot itself did badly, with moments to look at. `pipeline compare SETTING KIND` counts something for each kilometer with a setting one
way and the other, also when it changed during a drive. Roads and weather differ between the two, so a difference is a reason to test, not proof.
`chance_of_nothing` near 1 means there is nothing to see yet.
