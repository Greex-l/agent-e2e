# Fieldwork interaction notes

## Add print control · 按钮改名与定位器漂移

The catalog button used to say Add to basket. In the new layout Add print creates
the same basket item. The stable test ID is buy-print. For a click TimeoutError
during choose, confirm that exactly one matching button exists in the live DOM,
then check the receipt on both versions. A missing product is a separate issue.
按钮改名后先检查页面控件是否唯一，定位器变化不应改变价格预期。

## Intermittent rendering · 偶发失败

A mixed rollout may serve both versions of the print button during the same
build. Compare the first failing click with the passing attempt. A successful
retry is evidence of variation. A fixed sleep cannot distinguish two labels.
重试通过仍需分析两个版本的差异。

## Quantity and stock · 数量与库存

A basket holds 1 to 50 copies of the same print. The first click adds one.
A second click increments the count. Each new test should start with an empty
browser context unless it explicitly restores its own saved basket.
版画单价为四十美元，最多可添加五十张。
