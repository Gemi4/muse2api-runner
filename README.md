# muse2api-runner

Run [muse2api](https://github.com/czg86389-hub/muse2api) on GitHub Actions (free ubuntu runner, overseas network).

- `.github/workflows/run.yml` – starts muse2api + a small CDP control bridge + cloudflared quick tunnels, stays alive ~5h, re-triggered by schedule.
- `bridge.py` – helper HTTP API (auth: `X-Ctl-Key` == `MUSE2API_KEY`) to drive a login browser via CDP.
