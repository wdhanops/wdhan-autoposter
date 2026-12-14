# WD-HAN auto-poster

Posts clips of Lift Off and Wild Things to the band's own TikTok, Instagram and
YouTube accounts, pairing a clip with a hook from the control sheet. Spencer adds
clips and hooks; everything else runs on its own.

## How it works

- **Control sheet** ("WD-HAN Auto-poster control" in Drive): Hooks, Clips, Tags,
  Settings and Log tabs. Hooks and clips can be switched off with N in Active.
- **Clips folder** ("WD-HAN Auto-poster / Clips"): drop video files into the
  "Lift Off" or "Wild Things" subfolder. New files are added to the Clips tab on
  the next posting run. Add a new song by adding a subfolder with its name.
- **Intros folder** ("WD-HAN Auto-poster / Intros"): short openers (a reaction,
  a logo sting, someone hitting play). New files are added to the Intros tab.
  About `intro_share` percent of posts open with one, rotating so the least
  recently used comes next. Up to 4 seconds of each is used. An intro with its
  own sound plays that, then the song; a silent intro (or Sound set to "song")
  has the song play underneath. The hook shows over the intro and carries on.
- **Styles tab and Fonts folder**: each row is one look for the hook (font, text
  colour, outline, box, position, size, all caps). Switched-on looks rotate, and
  the same account never gets the same look twice in a row. Put .ttf or .otf
  files in the Fonts folder and name them in the Font column. Mistakes are
  explained in the Notes column; a row with a bad colour is skipped, and with no
  usable rows the five built-in looks are used. A look is only used for a hook
  that fits on screen in it.
- **Times**: each platform gets its own posting times each day, spread through
  the posting window and different every day (`autoposter/schedule.py`).
- **Scheduling ahead**: each run makes the videos for every open slot in the next
  `schedule_ahead_hours` (48 by default) and hands them to Upload-Post with their
  posting time, so posts go out on time even when GitHub's timer runs late or
  rarely. Upcoming posts show in Upload-Post's calendar. Because of this, a change
  to hooks, clips or tags shows up in posts made after the ones already booked.
  Setting paused to yes cancels the booked posts that haven't gone out yet.
  Test runs (DRY_RUN) only make the slot that's due now and never book anything.
- **Variety between posts**: clips are used whole, at the length they were
  uploaded. Each post rotates hooks without repeating a pairing, and changes the
  hook's look and position and whether it stays up or shows only for the opening seconds.
- **Quality checks**: loudness set to -14 LUFS, short audio fades, text kept clear
  of the apps' buttons and captions, and every finished video is checked (size, sound, length) before
  posting. Hooks too long to fit on screen are flagged in the Hooks tab's Notes.
- **Captions**: written per post by Claude (if an Anthropic key is set) or from
  simple templates, with up to 3 hashtags from the Tags tab (max_tags in Settings). Never lyrics.
- **Posting**: through Upload-Post's API. Every attempt is written to the Log tab.
- **Stats and Scoreboard tabs**: every check pulls the numbers for live posts from
  Upload-Post (first 2 hours after posting, then every 6 hours for 3 days, then daily
  to 30 days) into the Stats tab, one row per post. The Scoreboard tab ranks clips,
  hooks and hashtags by Score, where 100 is a typical post on the same platform and
  200 is twice the views, so YouTube and Instagram numbers can be compared. Posts
  under a day old aren't scored yet, and anything with fewer than 5 posts is marked
  early. Both tabs are rewritten by the poster, so edits there don't stick.

## Settings tab

| Setting | Default | Meaning |
|---|---|---|
| paused | no | yes stops all posting and cancels booked posts |
| posts_per_day | 3 | per platform, up to 10, capped at 2 per active clip |
| platforms | tiktok,instagram,youtube | which accounts post; add facebook once a Page is connected |
| window_start / window_end | 10:00 / 22:00 | posting window, 24-hour clock |
| timezone | America/New_York | for the window |
| tiktok_privacy | PUBLIC_TO_EVERYONE | SELF_ONLY for private testing |
| intro_share | 40 | percent of posts that open with an intro; 0 turns intros off |
| hook_full_share | 60 | percent of posts where the hook stays up the whole video |
| hook_min_seconds | 3.5 | shortest time a timed hook stays up |
| hook_max_seconds | 6 | longest time a timed hook stays up |
| max_tags | 3 | hashtags on each post, picked at random from the Tags tab |
| schedule_ahead_hours | 48 | how far ahead posts are made and booked in Upload-Post |
| song_mix | (blank) | share of posts per song, e.g. `Lift Off 75, Wild Things 25`; blank alternates songs; songs left out aren't posted |
| trial_reels_profile | (blank) | Upload-Post profile name holding the band's main Instagram; when set, trial reels post there (shows as `instagram_trial` in the Log) |
| trial_reels_per_day | 3 | trial reels a day on the main Instagram |
| trial_reels_share | if liked | `if liked` lets Instagram share a trial reel with followers when it does well; `never` keeps them off followers' feeds |
| stories | (blank) | which clips accounts also post each reel as a story, at the same time: any of `instagram,facebook`; shows as `instagram_story` / `facebook_story` in the Log |

## One-time setup

1. Create the three band accounts. Instagram must be a professional account.
2. Sign up for Upload-Post (Basic, about $24 a month), create one profile, and
   connect the three accounts to it. Note the profile name and API key.
3. In Google Cloud, create a project, turn on the Google Sheets API and Google
   Drive API, create a service account and download its JSON key. Share the
   control sheet (Editor) and the Clips, Intros and Fonts folders (Viewer) with the service
   account's email address.
4. Put this code in a GitHub repository. Add repository secrets
   `GOOGLE_SERVICE_ACCOUNT_JSON`, `UPLOADPOST_API_KEY` and, optionally,
   `ANTHROPIC_API_KEY`; and variables `CONTROL_SHEET_ID`, `CLIPS_FOLDER_ID`, `INTROS_FOLDER_ID`, `FONTS_FOLDER_ID`, `FACEBOOK_PAGE_ID` (only with more than one Page),
   `UPLOADPOST_USER`, and `DRY_RUN=1` for the first days.
5. Ask the distributor to allowlist the YouTube channel for Content ID, so the
   band's own clips don't get claimed.
6. Run the workflow by hand (Actions > Post clips > Run workflow) with dry run on.
   The videos are attached to the run to watch. When they look right, set the
   `DRY_RUN` variable to 0.

## Running locally

    pip install -r requirements.txt     # plus ffmpeg
    python -m pytest tests
    python -m autoposter.run --check    # is anything due?

## Google sign-in without a key file

Some Google organisations block service account keys. Then GitHub signs in as the
service account through Workload Identity Federation instead:

1. Create the repo first, so you know its name (github-name/wdhan-autoposter).
2. In Google Cloud Console, in the WD-HAN Auto-poster project, open Cloud Shell and run
   `scripts/google-keyless-setup.sh github-name/wdhan-autoposter` (paste the script's
   contents, or upload the file).
3. Add the two variables it prints, `GCP_WIF_PROVIDER` and `GCP_SERVICE_ACCOUNT`, to the
   repo's Actions variables. Leave the `GOOGLE_SERVICE_ACCOUNT_JSON` secret out.
