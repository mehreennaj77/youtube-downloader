# Public Media Desk
Flask interface for anonymous, public downloads. Run with Docker:
```sh
docker build -t public-media .
docker run --rm -p 10000:10000 public-media
```
Open http://localhost:10000. On Render choose a Docker Web Service, repository root, free instance and health check /healthz. Keep one process and one instance, as jobs and temporary files are local. Restarts discard results. For development install requirements.txt with Python 3.12, FFmpeg and Node 22+, then run flask --app app run.

Supports canonical YouTube watch, youtu.be, shorts and playlist links, Facebook watch, video and reel links, and Wikimedia Commons File pages. Availability is checked per item. Facebook downloads require an explicit public audience from the extractor and may be skipped even when viewable. Commons accepts publicly served file pages. No user credentials, browser cookies, DRM handling or generic URL extractor. Providers can reject hosting-provider IPs. Audio encoding and video conversion use FFmpeg. Source codecs and available resolutions depend on each upload. Quality selection is a ceiling. GIF output has no audio.

Jobs run one at a time, up to five links, ten playlist entries per link, 160 MiB per source stream, 200 MiB of finished batch files and ten minutes processing. Completed jobs expire after ten minutes. Unavailable playlist entries can be skipped by the provider. The job URL acts as a private download token.

## Run locally

Clone the repository and use the Docker commands above, then open http://localhost:10000. The same one-box interface checks public links from your computer. YouTube can still apply rate limits, availability rules, or sign-in requirements from any connection.

You can also paste a direct public MP4, WebM, OGV, or MOV file URL from Wikimedia Commons uploads or Blender's movie archive. These links download the provider's original file, up to 160 MB.
