# 🎄 DCA Elf — a personal agent on a Fly Sprite

Built during **Fly.io Hack-mas 2026** (Dec 26, 2026 – Jan 1, 2027).

**Live demo:** https://dca-elf-casoi.sprites.app

A Shanghai office worker dollar-cost-averages into a global ETF twice a
month and hunts ¥0.01 penny deals the rest of the time. DCA Elf lives on a
Fly.io Sprite, wears its ugliest sweater, and keeps both habits on rails:

- **Market snapshot** — VT / SHV latest close from Yahoo Finance public quotes.
- **DCA countdown** — next buy days (the 5th and 25th), so payday money
  gets invested before it gets spent.
- **Penny-deal radar** — fresh ¥0.01 posts from a public Chinese deal
  aggregator API (Taobao / Tmall / JD / Pinduoduo). Headline price ≠
  checkout price; the elf fetches, the human judges.
- **Chat brain via a Sprites connector** — questions go to OpenRouter
  through the **Sprites OpenRouter connector**. The API key lives in the
  connector and never enters the Sprite: at runtime the elf runs
  `sprite-env connectors find openrouter`, takes `connector.gateway_base_url`,
  and POSTs to `<gateway>/chat/completions` with **no Authorization header**.
  The gateway identifies the Sprite and attaches the credential.
- **Graceful fallback** — if the connector isn't connected yet, a
  deterministic rules engine answers from the same live data and the UI
  shows the connector's own `next_step` hint instead of failing silently.

## Run it

```bash
python3 app.py            # http://localhost:8080  (PORT env to change)
python3 -m unittest discover -s tests -v
```

Stdlib only — no dependencies, no keys in the repo, no personal data.
Locally there is no `sprite-env`, so the connector reports `unavailable`
and the rules engine answers. To point at a gateway explicitly (URL only,
still no key): `OPENROUTER_GATEWAY_BASE_URL=… python3 app.py`.

## Run it on a Sprite

1. Create a Sprite and copy this folder in.
2. Enable the **managed OpenRouter connector** for your organization
   (dashboard → Connectors → OpenRouter), with Sprite access for your
   Sprite. No OpenRouter account or key of your own is needed.
3. Inside the Sprite, verify and register the service:

   ```bash
   sprite-env connectors find openrouter   # expect match: connected
   sprite-env service register http --port 8080 -- python3 app.py
   ```

4. Open the Sprite's URL. Ask the elf: *"When is my next DCA day?"* or
   *"有什么一分钱线报？"*

## Environment

| Variable | Meaning |
|---|---|
| `PORT` | HTTP port (default 8080) |
| `DCA_DAYS` | Buy days of month (default `5,25`) |
| `OPENROUTER_MODEL` | Model for the chat brain (default `openai/gpt-4o-mini`) |
| `OPENROUTER_GATEWAY_BASE_URL` | Optional gateway override (tests/local) |

Connector spend is capped in code (30 asks/hour, 220 max tokens) so a
public demo can't run up a bill on the free plan.

## Story

This is a real routine, anonymized: twice-monthly DCA into a global ETF,
an emergency cushion in a T-bill ETF, and a five-minute penny-deal monitor
that has already surfaced ¥0.01 soy sauce and tissues. Boring on purpose —
the elf's whole job is making boring automatic.
