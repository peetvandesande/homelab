# web-visits

How many people visit sogode.com and cal.sogode.com, kept for good so that years
can be compared. Dashboard: `https://grafana.home:3000/d/homelab-visits`.

The raw logs cannot be kept that long: they hold visitors' addresses, and
sogode.com's privacy pages promise an end to them. The totals identify nobody.

## How it works

`web-visits` runs on lexie at 04:10 every night. It reads ruby's nginx access logs
for the day before from Loki, counts, and adds the totals to
`/var/lib/web-visits/days.json`, one record per site and day, never pruned. From
that file it rewrites `web_visits.prom` in node-exporter's textfile collector:

| Metric | Means |
|---|---|
| `web_visits{site,period,measure,start}` | visitors or pages in the day, week or month that began on `start` |
| `web_visits_year_before{…}` | the same a year earlier, under this year's `start` |
| `web_visits_page{site,path}` | how often each page was opened in the last 28 days |
| `web_visits_counted_until_timestamp_seconds{site}` | the end of the last day counted |

The date is a label, unlike in any other metric here, because Prometheus keeps 90
days. Query these as instant values, not over time.

**A visitor** is one address and browser on one day that opened a page and loaded
something else with it. Left out: bots by name, everything that loads the page
alone – on sogode.com about four in five of what calls itself a browser – and
private addresses, which are the owner at home or on the VPN. The figures are for
trends: an office behind one address may count once, a returning visitor whose
browser has the whole site cached is missed, and a bot that loads everything is
counted.

A week or month is its days added up, so someone who came on three days counts three
times. Counting them once would mean following people between days, which the
privacy pages say is not done.

## Invariants

1. **`days.json` is the only copy of the history.** Loki can refill 29 days and no
   more. It is in lexie's nightly backup on sally.
2. **Addresses and user agents are never written**, not to the file, the metrics
   or the journal. The paths under `/booking/`, `/reschedule/` and `/cancel/` are
   cut short too, since they carry a booking's secret id.
3. **A day whose log starts late or stops early is not recorded**, and is tried
   again every night while Loki holds it. jennie probes both sites all day, so a
   quiet log means lost lines. A gap is honest; a low count is not.
4. **Change how a visitor is counted, and the years no longer compare.** Note the
   date here if it has to be done.

`web-visits-stale` in Grafana fires when a site's last counted day is two nights old.
To count another site, add it to `SITES`; its log needs a site label in Loki.

## Working on this

`root/` mirrors what is installed on lexie, by the `web_visits` role in
`infra/ansible/ci.yml` – run by a person, since lexie is outside the runner's
reach. `tests/` runs in CI. To try it without touching lexie, set
`WEB_VISITS_STATE`, `WEB_VISITS_PROM` and, off the fleet, `SSL_CERT_FILE` to the lab
root.
