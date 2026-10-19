# Kick VOD support

The first Kick release accepts completed public recordings at
`https://kick.com/{channel}/videos/{uuid}`. Channel pages, live streams and
Kick Clips are rejected during job creation and again when the worker starts.

`src/kick_vod.py` is the boundary around Kick website endpoints. It resolves
metadata through `api/v1/video/{uuid}` or, only after a 404, the current web
video endpoint. It checks recording identity, channel, duration and completed
state. Replay chat uses reverse cursor pagination. It must reach the beginning
of the recording or exhaustion, reject repeated pages/cursors, and finish
before `kick_chat_{uuid}.json` is marked complete. A network error, rate limit,
missing replay or insufficient audience signal fails the job with a readable
reason. The quota settlement path releases reserved minutes for failed jobs.

The shared Twitch/Kick scorer consumes recording-relative seconds, author IDs
and message text. Twitch keeps its existing sampled chat fetch. Kick requires
at least 20 messages from five authors, and a selected five-second peak needs
at least three authors. The active Twitch `chat` or `media` model can rank Kick
candidates; model diagnostics record `trained_for=twitch` and
`applied_to=kick`. YouTube replay models are incompatible.

Kick's website replay endpoints are outside the [documented Chat API](https://github.com/KickEngineering/KickDevDocs/blob/main/apis/chat.md).
The [independent replay implementation](https://github.com/75ohmantenna/chat-downloader-fork/blob/master/docs/kick-integration-guide.md)
describes the reverse cursor and current metadata fallback. If yt-dlp's VOD
extractor fails, the media path retries the validated HLS URL from metadata;
Kick VOD extractor failures have been [reported upstream](https://github.com/yt-dlp/yt-dlp/issues/17284).

## Verification before release

1. Run `python tests/run_all.py kick_source detection scan_concurrency
   moment_pool local_ml_output quota source_credit` and `npm run build`.
2. Use two currently available completed VODs, one with dense and one with
   sparse but sufficient chat. Check title, duration, full chat pagination,
   selected peaks, generated MP4s, clip identity, history and widening.
3. Probe the MP4 duration with FFprobe. Compare a frame near each end of the
   clip with a frame read independently from the VOD HLS at the recorded
   absolute `render_window` timestamp. Allow normal encoding differences, but
   investigate a temporal shift of half a second or more.
4. Exercise Twitch and YouTube through the unchanged `/api/jobs` paths before
   shipping. Kick is ready for release only after real VOD media succeeds in
   the target environment.
