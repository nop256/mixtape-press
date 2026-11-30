# Mixtape Press

Mixtape Press is an open-source Linux desktop app for turning a text file of YouTube links into a folder of MP3s. Give it one video per line. It downloads the best available audio, encodes each track at MP3 VBR quality 0, and tags it with the video metadata.

I built Mixtape Press as a portfolio project to demonstrate how a desktop interface can manage a long-running batch job. A PySide6 window reports progress while a worker runs yt-dlp and FFmpeg. Each track is converted in a temporary directory and moved into the output folder once complete, so stopping midway leaves the finished tracks ready to play.

## Run locally

You’ll need a Linux desktop, Python 3.11 or newer with `venv`, Node.js 22 or newer, and FFmpeg with `ffprobe` and the `libmp3lame` encoder. The app uses Node.js when yt-dlp needs to run YouTube’s player scripts. [yt-dlp runtime requirements](https://github.com/yt-dlp/yt-dlp/wiki/EJS#node)

```sh
git clone https://github.com/nop256/mixtape-press.git
cd mixtape-press
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

## Make a playlist

Save your links in a UTF-8 text file. Blank lines and lines beginning with `#` are ignored. You can try the two trailers in the [example playlist](examples/playlist.txt).

```text
# Sintel trailer
https://www.youtube.com/watch?v=HOfdboHvshg

# Overgrown teaser
https://www.youtube.com/watch?v=39h7ZJbRcsw
```

1. Click **Choose file…** and select your playlist.
2. Use **Choose folder…** to set a destination, or keep the default of `~/Music/Mixtape Press`.
3. Click **Download MP3s**. The activity panel shows each result and flags individual links that fail.
4. Click **Open output folder** to find your tracks.

### Retry failed downloads

If any links fail, click **Open failure report** in the activity panel. Mixtape Press saves `failed-links.txt` in the output folder, adding a number such as `failed-links-2.txt` for later batches. Each entry contains the original link with the song or video title on a `#` comment line above it when available. Choose the report with **Choose file…** to retry just those links.

## Download history

Each output folder keeps a small text log named `.mixtape-press-history.txt`, with one YouTube video ID per completed download. A watch URL and a short share link for the same video count as one track. You can rerun a playlist after renaming, moving, or deleting an MP3 and the app will still skip that video. Failed and interrupted downloads can be retried.

When you start a download or apply a batch rename, Mixtape Press also imports IDs from existing filenames such as `Title [videoID].mp3`. To intentionally download a second copy, choose a new output folder.

## Batch rename MP3s

Click **Batch rename…** for the selected output folder. The first preview removes square-bracketed groups, including the brackets. For example, `Night Drive [Live] [HOfdboHvshg].mp3` becomes `Night Drive.mp3`.

You can also choose **Parentheses and their contents** or **Exact text**. Exact text is case-sensitive and removes every occurrence of the text you enter. Click **Preview** after changing the rule, review the original and proposed filenames, then click **Rename** to apply the ready rows. The preview flags empty names and naming conflicts so both originals are preserved. Renaming changes only filenames and keeps the audio and embedded tags intact.

## License

Mixtape Press is open source under the [MIT License](LICENSE).
