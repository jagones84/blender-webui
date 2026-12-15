# Tailscale Serve (tailnet-only HTTPS)

The backend listens on `127.0.0.1:8082` only. Publication inside John's
tailnet (same pattern as longrun :8444 and the trading-bot WebUI :8446):

```sh
tailscale serve --bg --https=8447 http://127.0.0.1:8082
tailscale serve status   # :8447 -> 127.0.0.1:8082
```

URL: https://spark-6263.tail5c24b6.ts.net:8447/
No public (Funnel) exposure: do not add `--funnel`.
