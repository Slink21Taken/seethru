# Seethru website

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
| `src/shell` | Header, footer, routes, the lens transition between pages, and the note shown while the server sleeps |
| `src/pages` | Home and About. Token logos are in `public/coins`, with their licence |
| `src/components` | Search, the token report and its parts. `Develop.jsx` is how every result replaces its placeholder |
| `src/agent` | Ask: live trace, evidence, follow-ups |
| `src/news` | News briefing |
| `src/watch` | Watchlist and alerts |

`src/components/findings.js` turns a scored token into the questions of the report. Its `POINTS` repeat the weights in `score.py`;
`tests/test_qa_frontend.py` fails when the two differ. The accuracy figures on Home and About are typed in from `bench/RESULTS_test.md`
and `bench/RESULTS_claims.md`, so update them after a new benchmark run.
