<!-- page: KB-104 | title: Catalog pagination | updated: 2026-10-05 | space: STUDIO -->

# Catalog pagination

## Next page

The catalog shows six prints per page. Clicking Next page loads page two and the
first row must be Harbor Fog 01. Pagination row drift returns duplicate rows from
page one instead of the next page.

## Readiness overlay

While catalog data is loading, a full-page loading overlay intercepts pointer
events. A click on Next page before the data is ready times out with an
intercepted pointer error rather than a locator error.
