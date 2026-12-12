# Sentinel website

React 19 + Vite. No UI library; design tokens live in `src/tokens.css`.

```bash
npm install
npm run dev        # http://localhost:5173, talks to the API on http://localhost:8000
npm run lint
npm run build
```

`VITE_API_BASE` is the API address (see `.env.example`). It must be set on Vercel; without it the built site looks for the API on
port 8000 of its own host.

| Folder | What |
| --- | --- |
| `src/components` | Token cards, search, layout |
| `src/agent` | Ask: live trace, evidence, follow-ups |
| `src/news` | News briefing |
| `src/watch` | Watchlist and alerts |
