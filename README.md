# SCP Theme Reader

An unofficial reader for the [SCP Wiki](https://scp-wiki.wikidot.com/) that sorts every entry by **theme** and **series**, built for one-handed reading on a phone. It installs as an app from Chrome and works offline.

**Open it:** https://grandpaseth85-blip.github.io/scp-reader/

## Features

- 19 themes built from the wiki's own tags (Horror, Impossible places, Deep water…), which you can combine and narrow by tag, object class and reading time
- Series I–X in number order, with jump links by hundreds, like the wiki's series pages
- The full text of about 9,800 entries, with their images, captions and image credits
- Saved list, read marks and "continue reading"
- Display settings: theme (including sepia and true black), font, text size, line spacing, margins and alignment
- Thumb-friendly reading bar, tap-to-scroll, and a left- or right-handed layout
- Offline reading: tap **Save these offline** on any list

## Install on Android

Open the link above in Chrome, then tap **Install app** on the home screen (or **⋮ → Install app / Add to Home screen**).

## How it updates

A GitHub Actions workflow (`.github/workflows/build.yml`) runs every night. It pulls the latest dump from the [SCP Data API](https://github.com/scp-data/scp-api), rebuilds the site with `tools/build.py`, downloads and resizes any new images (kept in the Actions cache between runs), and deploys to GitHub Pages. You can also run it by hand from the **Actions** tab.

## Layout

| Path | What it is |
|---|---|
| `web/` | The app: `index.html`, the offline service worker `sw.js`, the manifest and icons |
| `tools/build.py` | Turns the SCP data into the site: cleans articles, extracts image credits, assigns themes |
| `tools/themes.json` | Theme names and the wiki tags that belong to each |

To build locally: clone `scp-api`, then `python tools/build.py --data scp-api/docs/data/scp --out site` and serve `site/` with any static server.

## Licensing

- **SCP Wiki content** (articles and images) is by its credited authors and licensed under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/). This site reformats the text and resizes the images; those adaptations are released under the same license. Each article shows its author, source link and image credits. See the wiki's [Licensing Guide](https://scp-wiki.wikidot.com/licensing-guide).
- **The app's code** (everything in `web/` and `tools/`) is released under the MIT License; see `LICENSE`.

This project isn't affiliated with the SCP Wiki.
