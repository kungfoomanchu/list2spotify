# list2spotify

Turn a list of albums (e.g. AllMusic's year-end Best Of) into a Spotify playlist.

## One-time setup

1. Create an app at <https://developer.spotify.com/dashboard>:
   - Redirect URI: `http://127.0.0.1:8888/callback`
   - API: **Web API**
2. Copy the app's **Client ID** (not the Client Secret, which isn't needed).

## Each session: log in

```bash
python3 auth.py url YOUR_CLIENT_ID
```

Open the link, click **Agree**, then copy the address your browser lands on (the page
won't load, which is expected) and run:

```bash
python3 auth.py exchange 'http://127.0.0.1:8888/callback?code=...'
```

The token is stored at `~/.config/list2spotify/token.json` (override with
`SPOTIFY_TOKEN_FILE`), outside this repo.

## Make a playlist from a list

1. Create `lists/<name>/albums.tsv`, one album per line, tab-separated:

   ```
   artist <TAB> album <TAB> section <TAB> spotify_album_id <TAB> disc
   ```

   `section` (e.g. `main`, `Classical & Opera`) `spotify_album_id` and `disc` are optional.
   Sections appear in the playlist in the order they first appear in the file. Use
   `spotify_album_id` only to pin an album the search gets wrong,
   and `disc` to add just one disc (e.g. a DJ mix without its unmixed bonus disc).

2. Match the albums on Spotify:

   ```bash
   python3 list2spotify.py match lists/<name>/albums.tsv lists/<name>/matched.tsv
   ```

   Review any `CHECK` or `NOT_FOUND` rows. Fix them by pinning an album ID in `albums.tsv`, then re-run.

3. Optional: write a checklist with links:

   ```bash
   python3 list2spotify.py checklist lists/<name>/matched.tsv lists/<name>/checklist.md "Title"
   ```

4. Build the playlist:

   ```bash
   python3 list2spotify.py build lists/<name>/matched.tsv "Playlist name"
   ```

   Add `--public` for a public playlist, and `--description "text"` to set its description.

## Top up a playlist when its list changes

Update `albums.tsv`, run `match` again, then:

```bash
python3 list2spotify.py topup lists/<name>/matched.tsv PLAYLIST_ID --dry-run
```

Drop `--dry-run` to add the albums. New albums go at the end; albums that left the
list stay in the playlist, and nothing is reordered.

## Matching rules

- Prefers the standard edition over deluxe, expanded or remastered versions, and skips instrumental versions.
- Prefers releases from 2026/2025. Update the year weights in `score()` for other years.
- For `Composer: Work` titles it also tries each half of the title.

## Safety

The tool only creates playlists and adds tracks. It has no code that deletes,
unfollows or removes anything, and HTTP DELETE is blocked outright. `build`
refuses to reuse an existing playlist name. `--into PLAYLIST_ID` only resumes an
interrupted build whose contents match the start of the same list.

## Known quirk

Spotify may create the playlist as public even when asked for private, and
ignore later attempts to change it through the API. Make it private in the app:
**⋯ → Make private**.
