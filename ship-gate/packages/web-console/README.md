# Watch console

Vite app for the Ship Gate console: the Setup page, the live canvas, the pairing panel and the Judges' asks view. It can Stop and Pause any gate and can answer a built-in demo gate; a release from CI is answered on the paired phone. The Docker image builds it and the API serves it at `/`. In dev it proxies `/api`, `/healthz`, `/ws`, `/phone` and `/static` to the local API on port 8741.

```bash
npm install
npm run dev
npm run build
```
