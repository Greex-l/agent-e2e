# Offer rules

## Receipt total and discount · 优惠码折扣和总价

PAPER10 deducts ten percent from the entire subtotal. One print at $40.00
receives a $4.00 discount, leaving a $36.00 total. A confirmation message alone
does not prove the correct amount was charged. Check both rows. A correct
discount with an unchanged total is a possible product regression.
优惠码生效后若折扣正确但总价没有降低，保留断言并报告价格缺陷。

## Invalid replacement · 无效优惠码

Submitting EXPIRED after PAPER10 clears the previous discount. The UI displays
Code not recognized. The final amount returns to the original subtotal.
无效优惠码会移除原来的优惠，检查提示和最终价格。

## Repeat submission · 重复提交

An offer is idempotent. Entering PAPER10 twice must not stack the discount.
The customer receives ten percent once, including a basket with two prints.
重复提交不应叠加折扣。
