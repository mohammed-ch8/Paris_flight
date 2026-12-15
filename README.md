# Paris Flights agent

Watches **direct** flights from **Casablanca (CMN), Fès (FEZ), Rabat (RBA)** to **Paris (CDG, ORY, BVA)** for **3-7 Jan 2027**.

- Every run it builds a list sorted by price and sends it to your phone (once a day).
- If any price changes, or a new direct flight appears, you get an alert straight away after the run that detects it.
- A dashboard (installable on your home screen) shows the sorted list, price changes and a small price history per flight.

Prices come from Google Flights through SerpApi. The agent is `agent.py` (standard library only, no installs needed).

## Setup (about 15 minutes)

### 1. Phone alerts with ntfy
1. Install the **ntfy** app (iOS / Android).
2. Pick a long random topic name, for example `paris-flights-k7x2q9m4w8`. Anyone who knows the name can read your alerts, so keep it private.
3. In the app, subscribe to that topic.

### 2. Flight data key (SerpApi)
1. Create a free account at serpapi.com and copy your API key.
2. The free plan is 250 searches/month. One full run costs 5 searches (one per date), so one run a day uses about 150/month.

### 3. GitHub
1. Create a new **public** repository and upload everything in this folder. (GitHub Pages is free only for public repos, so the dashboard and the price data are public. Nothing personal is in there.)
2. Settings > Secrets and variables > Actions:
   - **Secrets**: `SERPAPI_KEY` and `NTFY_TOPIC`
   - **Variables**: `DASHBOARD_URL` = your dashboard address (step 4), so alerts open the dashboard when tapped
3. Settings > Actions > General > Workflow permissions: **Read and write**.
4. Settings > Pages: deploy from branch `main`, folder `/docs`. Your dashboard will be at `https://<your-user>.github.io/<repo>/`.
5. Actions tab > **Check flight prices** > **Run workflow** to do the first run. It sends you the first list.

### 4. Home-screen app
Open the dashboard URL on your phone.
- **Android (Chrome)**: menu > *Install app* / *Add to Home screen*.
- **iPhone (Safari)**: Share > *Add to Home Screen*.

## Settings (`config.json`)

| Key | Meaning |
|---|---|
| `origins`, `destinations` | Airport codes |
| `date_from`, `date_to` | Departure date range |
| `direct_only` | `true` = no stopovers |
| `currency` | `EUR`, `MAD`, ... |
| `price_change_threshold_eur` | Smallest change that triggers an alert |
| `round_trip_return_date` | Optional: add this key with a date (`"2027-01-10"`) for round-trip prices. Leave it out for one-way |

## How often does it check?

The workflow runs once a day (`cron` in `.github/workflows/check-prices.yml`). On the free SerpApi plan you can afford at most about 1.6 runs a day. To check more often you need a paid SerpApi plan, or fewer dates/airports per run.

## Testing without a key

```
PROVIDER=mock python agent.py
```

Run it twice: the second run shows price changes using fake data. Delete `docs/data/*` afterwards so test data does not mix with real data.
