# SEO dashboard

A self-hosted SEO tracker for your sites and their competitors. One Docker container, one database file, and only free data sources.

## Install on the Mac mini (Ubuntu)

You need Docker with the Compose plugin. The [official Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/) covers it. The image builds on both Intel and Apple silicon.

1. On the Mac mini, download the code:

   ```bash
   git clone https://github.com/gevansscc/SEO.git seo-dashboard && cd seo-dashboard
   ```

2. Create the settings file and set `ADMIN_PASSWORD` and `TZ` in it:

   ```bash
   cp .env.example .env
   ```

   ```bash
   nano .env
   ```

3. Build and start:

   ```bash
   docker compose up -d --build
   ```

4. Open `http://<mac-mini-address>:8642` from any device on your network. `hostname -I` prints the address.

If Docker says "port is already allocated", another service is using that port. List the ports in use, set `PORT` in `.env` to one that is not listed, and start again:

```bash
sudo ss -tlnp
```

It starts again by itself after a reboot, as long as Docker does (`sudo systemctl enable docker`).

## What it does

| Page | What you get | Source | Setup |
|---|---|---|---|
| Overview | Clicks, health, links, gains, drops and alerts | All of the below | |
| Keywords | Your average position per keyword, 16 months of history, quick wins | Google Search Console | Free key |
| Keyword ideas | What people type into Google | Google autocomplete | None |
| Topic gap | Phrases competitors use in titles and headings that you do not | Built-in crawler | None |
| Backlinks | Linking sites, authority, new and lost links, link gap | Common Crawl | Start a scan |
| Competitors | Side-by-side links, content, health and speed | All of the above | |
| Site audit | 28 checks, with the affected pages and how to fix each one | Built-in crawler | None |
| Page speed | Core Web Vitals and Lighthouse scores | Google PageSpeed | Free key |

Keys go in on the **Connections** page, which lists the steps for each one.

## What free data cannot do

- **Competitor rankings.** Google only shares rankings with a site's owner. Topic gap and link gap are the closest free substitutes.
- **Exact search volume.** Search Console impressions are close to real demand for keywords where you rank in the top 10. Bing volume is an optional guide for the rest.
- **Exact backlink pages and anchor text.** Common Crawl's graph lists which domains link to which.
- **JavaScript-only pages.** The crawler reads the HTML a server sends. A site that builds its pages in the browser will look thin.

## How it behaves

- **Schedule:** checks start at `SCHEDULE_HOUR`. Search Console refreshes daily and Bing weekly. Audits follow each project's schedule.
- **Backlink scan:** off until you start it on the Connections page. It streams about 11 GB. A test scan took 9 minutes on a fast connection, and a home line will take longer. A dropped connection resumes, but restarting the container means starting the scan again.
- **Authority score:** a log scale of the site's rank among all domains in Common Crawl. 100 is the top-ranked site. It will not match Semrush or Ahrefs scores.
- **Health score:** each page loses 50 points per error type and 12 per warning type, down to zero, and the score is the average page. No HTTPS costs 10 more points and no sitemap costs 3.
- **Crawler:** identifies itself as `SEODashboardBot/1.0`, follows robots.txt, makes at most four requests at a time and refuses private network addresses.

## Look after it

- **Access:** the dashboard uses plain HTTP and is meant for your home or office network. Do not forward its port on your router. To reach it from elsewhere, use a VPN such as Tailscale or WireGuard. Docker's published ports bypass `ufw` rules.
- **Keys:** saved in the database without encryption, readable only by the container's user. Backups contain them too.
- **Backups:** made nightly inside the data volume, with the newest seven kept. Copy them somewhere else with:

  ```bash
  docker compose cp seo-dashboard:/data/backups ./backups
  ```

- **Update to the newest version:**

  ```bash
  git pull && docker compose up -d --build
  ```

- **Logs:**

  ```bash
  docker compose logs -f
  ```

- `docker compose down` keeps your data. `docker compose down -v` deletes it.

## Develop

```bash
pip install -r requirements.txt pytest httpx2 && python -m pytest
```

| File | Role |
|---|---|
| `app/main.py` | API, sign-in, exports |
| `app/jobs.py` | Queue, schedule, alerts |
| `app/crawler.py` | Crawler and audit checks |
| `app/links.py` | Common Crawl backlink scan |
| `app/sources.py` | Search Console, PageSpeed, autocomplete, Bing |
| `app/topics.py` | Topic gap |
| `app/db.py` | Database |
| `app/static/` | The interface, plain JavaScript with no build step |
