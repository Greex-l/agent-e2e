<!-- page: KB-102 | title: Basket cleanup | updated: 2026-10-03 | space: STUDIO -->

# Basket cleanup

## Owned basket fixture

Create a synthetic basket through the API with a unique id before the browser
opens. Register cleanup immediately and delete only the owned basket. Verify the
cleanup with a GET that returns 404. Never delete a pre-existing basket.

## Cleanup evidence

Setup and cleanup signals must reconcile. A test with unknown cleanup evidence
is blocked rather than reported as passed.
