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

To add tracks or retry failures, edit the playlist and run it again with the same output folder. Mixtape Press recognizes finished tracks by the YouTube video ID in filenames such as `Title [videoID].mp3`.

## License

Mixtape Press is open source under the [MIT License](LICENSE).
