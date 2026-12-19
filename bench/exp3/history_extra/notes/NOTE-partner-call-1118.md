# NOTE-partner-call-1118: Partner onboarding call, 18 November 2026

**Attendees:** Dana Whitfield (ledgerkit maintainer), Efua Mensah (integrations), Tomasz Lindqvist (partner, Harbor Supply ops), Rhys Okafor (partner, platform engineering)
**Notes by:** Efua

## Partner systems

Harbor Supply runs order management on a homegrown service and a nightly batch that writes invoices into their ERP. Tomasz wants ledgerkit to generate the invoice documents and hand them over, so their importer doesn't have to recalculate tax. Rhys confirmed the importer is a single HTTP endpoint that accepts JSON and nothing else for now. CSV is out of scope.

## Auth

Rhys said they'll issue a per-environment API key and want it sent in a request header, not a query string. Dana asked whether they need request signing. Rhys thinks not, but he'll check with their security group and confirm by email. Nothing is decided until he does.

## Rate limits

Tomasz didn't know their current limits. Rhys will find the numbers from the gateway config and send them over. We should not hard-code anything on our side until we have them. Dana noted that the nightly batch probably means bursts, not steady traffic, so we'll want retry behaviour in the export module either way.

## Test accounts

Harbor will create two sandbox tenants this week. One is for a single-currency store and one is for a store that sells in two currencies, so we can test the `currency` and `money` paths together. Efua asked for at least one account with discounts on the invoice level, not only per line.

## Payload format

We spent most of the call on this. Dana had drafted something bigger and Rhys wanted it flatter, so we settled on the shape below. This is what we agreed for their importer:

For the JSON payload: the top-level object has the keys schema_version (the integer 2), region, currency and lines, in that order. Each line has sku, qty (an integer), unit and line_total, in that order, where unit and line_total are strings with exactly two decimals. Money is never sent as a JSON number.

Tomasz asked why the strings matter when their ERP can parse decimals. Dana explained that the export module formats money through `money` and the team doesn't want float rounding creeping in on the way out. Rhys was fine with it once he saw the sample output. Efua will add a fixture to the export tests that matches this shape exactly.

## Timelines

- 20 Nov: Harbor sends API key details and the rate-limit numbers.
- 25 Nov: sandbox tenants ready.
- 2 Dec: Efua has the export fixture passing against a stub of their endpoint.
- Mid-Dec: first end-to-end run against sandbox. Tomasz wants to be in the room for that.

Dana is still unsure whether the `dates` module handles their fiscal-period boundaries; she'll look at that before the December run.

## Actions

- Rhys: confirm signing requirement, send rate-limit config.
- Tomasz: create sandbox tenants.
- Efua: export fixture and stub endpoint.
- Dana: review fiscal-period handling in `dates`.
