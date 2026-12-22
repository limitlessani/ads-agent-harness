# What the synthetic connectors copy, and what is assumed

Checked against public docs on 22 Dec 2026.

| Connector | Confirmed in the docs | Assumed or not confirmed |
|---|---|---|
| Meta Marketing API | Insights endpoint, `level`, `time_range`, `time_increment`, numbers returned as strings, ad set `ACTIVE`/`PAUSED` | Shape of `actions` items; `daily_budget` in paise (docs only state minor units for bids) |
| Meta lift studies | Exist, but the docs say access is limited and needs a Meta rep | So the harness has no lift tool and must test by changing spend |
| Google Ads REST | `googleAds:search` and `campaignBudgets:mutate` paths, camelCase in requests | camelCase in responses; conversions field names |
| Shopify Admin GraphQL | `orders`, `customerJourneySummary.lastVisit.utmParameters`, `read_orders`, protected customer data access | Orders older than 60 days need extra approval, so the connector only shows about 8 weeks |
| Courier (Shiprocket-like) | Nothing: the API reference could not be read | All field names and statuses |

Google's official MCP server cannot change budgets, so a real version would use the Google Ads API.

In the real Meta API an ad has no "angle" field. Here the simulator needs one to decide how the ad performs.
