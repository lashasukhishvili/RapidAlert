# RapidAlert Cloud v0.3 — deployment instructions

**Research monitoring only. No operational S-wave alert is generated from live waveforms.** The separate earthquake simulator is synthetic. A browser connection or a catalogue record is not proof of live station availability. The dashboard marks a station fresh only after receiving recent samples; it never substitutes demo data for missing real data.

## What to deploy

- `site/`: static HTML, config.js, simulation, and Netlify headers. No build dependencies for manual upload.
- `backend/`: persistent Python acquisition service (ObsPy, STA/LTA, optional PhaseNet, FastAPI WebSocket), station inventory, Dockerfile, and tests.
- `netlify.toml` + `configure.mjs`: optional Git-based Netlify deploy with environment variable injection.
- `render.yaml`: optional Render Docker web service blueprint (paid always-on Starter plan; review price/resources before creating).

Netlify serves the UI. The acquisition service must continue processing with no website visitors. Netlify's Node Server can handle WebSockets but can scale to zero, and the existing acquisition stack uses Python; do not put it in short-lived functions. The browser connects directly to the backend over WSS, not through a Netlify proxy.

## A. Publish Netlify frontend

1. Go to https://app.netlify.com/drop and upload the extracted `site` folder (the separate frontend ZIP contains these same files at its root). The homepage will initially show 'Backend not configured'.
2. Copy the exact HTTPS origin Netlify assigns (e.g. `https://rapidalert-example.netlify.app`, an example only). No trailing path.
3. Alternatively push the full repository to GitHub, connect the repo to Netlify, and keep the settings from `netlify.toml`. Once the backend exists, set `RAPIDALERT_BACKEND_URL` in Netlify's build environment to its HTTPS origin and redeploy. Manual Drop does not execute the build command.

## B. Deploy always-on backend (Render example)

1. Put the full extracted project into a GitHub repository. For public deployment, use only station feeds whose redistribution is authorized; do not commit internal server credentials or private station metadata.
2. Go to https://dashboard.render.com/ and create a Blueprint using that repository and `render.yaml`, or create a Docker Web Service manually: Root Directory `backend`, Dockerfile `./Dockerfile`, Health Check `/healthz`, one instance, paid always-on plan. The container uses the assigned `PORT`, listens on `0.0.0.0`, and starts in **live acquisition** mode by default. No simulation flag is set. Use a larger instance if memory/CPU requires it.
3. Set `ALLOWED_ORIGINS` to your exact Netlify HTTPS origin (comma-separated for multiple authorized sites). For testing the backend's own UI, its same-origin browser connection is accepted. This is a browser-origin safeguard, not authentication; the HTTP endpoints are publicly readable and non-browser clients can connect. Do not publish restricted streams; use institutional authentication and a private deployment if necessary.
4. Deploy and copy the actual backend HTTPS URL, then open `<backend URL>/healthz`. `ok:true` means the process runs, not that seismic packets are arriving. `<backend URL>/api/status` returns acquisition state and counts.
5. Enter that backend origin into the Netlify website's connection field and press Connect. The preference is saved locally in that browser. For every visitor to connect automatically, edit `site/config.js` to set `window.RAPIDALERT_BACKEND_URL = "https://YOUR-ACTUAL-BACKEND-HOST";` and upload `site` again, or use the Git build environment described in A.
6. Check SeedLink Connections, Fresh stations, Latest sample age and the waveform plot. If providers show retrying or no matching stations, inspect logs and ensure the host permits outbound TCP port 18000 and DNS. A healthy `/healthz` with zero fresh stations is NOT a successful live-data test.

Free Render instances can sleep and are not suitable for continuous acquisition. The paid plan in the example is a design choice, not a purchase or deployment made for you. The Docker build and hosting platform could not be tested in the authoring environment.

## C. Institutional server instead of Render (preferred for low-latency GO data)

From the `backend` directory on a Linux server with Docker:

```sh
docker build -t rapidalert-cloud .
docker run -d --name rapidalert --restart unless-stopped -p 127.0.0.1:8000:8000 -e ALLOWED_ORIGINS=https://YOUR-SITE.netlify.app rapidalert-cloud
```

Configure a TLS-enabled reverse proxy (e.g. Caddy, nginx) on your real domain, forwarding `/ws` with WebSocket upgrades and the API to localhost:8000. Example Caddyfile, substituting the domain and configuring DNS first:

```
seismic.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

Use HTTPS and open only 443 (and 80 if needed for certificates); permit outbound 18000. Use NTP on the host. Then enter `https://seismic.example.org` (your actual domain) in the Netlify dashboard. On an institutional host with network access to NSMC, set `NSMC_SEEDLINK` to its `host:port` via runtime environment (not frontend or public Git). For the Docker command add `-e NSMC_SEEDLINK=YOUR_INTERNAL_SERVER:18000`. Internal host display is redacted, but waveforms and station identities are still visible on the dashboard. Confirm permission before sharing.

## D. Optional PhaseNet

Default deployment uses continuous STA/LTA; these are *unclassified candidate onsets*, not verified P phases. To enable experimental three-component PhaseNet comparison, build Docker with `--build-arg INSTALL_PHASENET=1` and set runtime `PHASENET=1`. On Render set both environment variables to `1` and rebuild (choose sufficient RAM/CPU for PyTorch; starter may be insufficient). The backend loads pretrained weights from SeisBench at startup, requiring outbound HTTPS. It reports model failure rather than substituting artificial picks. Actual model inference and timing have not been verified. PhaseNet comparison is not an alert engine.

## E. Live sources and inventory

Public endpoints in `backend/config.json`: EarthScope `rtserve.earthscope.org:18000`, GEOFON `geofon.gfz.de:18000`, ORFEUS `eida.orfeus-eu.org:18000`. EarthScope's legacy SeedLink v3 is documented as supported. One connection per provider; subscription filters use the preliminary 50-station list. Metadata, station coverage and permissions are incomplete. All stations are requested only if advertised in parseable inventories (otherwise candidate requests are attempted). A provider that archives a station may not stream it. No live availability guarantee.

Provider docs:
- https://docs.earthscope.org/service/seedlink
- https://geofon.gfz.de/waveform/seedlink.php
- https://www.orfeus-eu.org/data/odc/realtime/

Real-time quality metrics: freshness <=30 s, arrival age p95 over recent packets, rolling 60 s coverage, and gap count. STA/LTA rejects packet ages over 15 s and invalid future times. These are provisional research criteria; coverage includes transport delay. The browser invalidates displayed live status after 8 seconds without status updates, subject to browser scheduling. No synthetic fallback. Maximum 20 simultaneous WebSocket clients per instance, one instance by default, decimated waveform display. Not a production load-tested service or authenticated access-control system. Do not issue emergency alerts based on this dashboard.

## F. Local testing and remaining work

Python 3.12, from backend: `pip install -r requirements.txt`, then `python server.py` (live) or `python server.py --demo` (explicit synthetic mode only). Open http://127.0.0.1:8000. To run the regression tests install `httpx` and run `python -m unittest tests test_detectors test_cloud -v`.

13 tests passed in the authoring environment with synthetic or mocked packets (including cross-origin acceptance/rejection and acquisition callback). Frontend JS syntax and Netlify config generation passed. DNS access to actual providers is unavailable in the authoring environment, ObsPy and Docker are not installed there, so actual upstream decoding, cloud build, live latency, station count and PhaseNet inference remain unverified. The separate simulation does not consume real waveforms. Automatic live multi-station association, hypocentre estimation, regional P/S travel times, shaking thresholds, and prospective validation are prerequisites for any real early warning.


### SeedLink timeout hotfix
The acquisition worker now initializes EasySeedLinkClient without autoconnect, sets an explicit 60-second timeout, and connects only after configuring that timeout. This addresses the shared float/NoneType error seen on ObsPy 1.5.2 in Render. Actual provider connectivity still needs verification after deployment.
