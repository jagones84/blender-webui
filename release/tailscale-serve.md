# Tailscale Serve (tailnet-only HTTPS)

The backend listens on `127.0.0.1:8082` only. Publication inside your
own tailnet:

```sh
tailscale serve --bg --https=8447 http://127.0.0.1:8082
tailscale serve status   # :8447 -> 127.0.0.1:8082
```

URL: https://<your-host>.<your-tailnet>.ts.net:8447/
No public (Funnel) exposure: do not add `--funnel`.
