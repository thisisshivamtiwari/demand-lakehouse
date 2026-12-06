"""Marketing reporting: ad-platform and CRM exports into one weekly report that says what it does not know.

Pandas only (no Spark): the exports a small business gets are a few thousand rows a month. The lakehouse
ideas carry over: a declared schema per source, expectations before anything is summed, and a status per source
(verified / stale / failed / missing) that the report shows instead of quietly summing what it has.
"""
