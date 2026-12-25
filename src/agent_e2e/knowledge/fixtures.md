# Test data ownership

## Restore a saved basket · API 造数与清理

A restored basket is created with an isolated resource key using the setup API.
Verify the subtotal through the UI. Cleanup issues DELETE only for that key and
a final GET must return 404. A conflict must not delete a pre-existing basket.
每条用例使用独立的购物篮，接口造数失败时也要检查资源清理结果。

## Fixture and service incident · 环境异常

If setup or teardown fails, inspect service availability before editing any test.
A response error, missing fixture or unavailable catalog can block the rest of
the scenario. Preserve the failing phase. Never manufacture a successful receipt.
服务异常先排查环境，不要改动断言。
