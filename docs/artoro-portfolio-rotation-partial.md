# ARTORO saved portfolio: frozen holdings and cash reserve

- Keep priced holdings with zero observed trading outside both sell proceeds and buy allocations. Return them explicitly with quantity, marked value, reason, and reference session. The result and weights for the tradable sleeve are labelled partial.
- Keep the existing rejection for missing holding prices or mixed reference sessions. If no held positions are tradeable, do not emit orders.
- Saved portfolio rotation defaults to 5% cash after estimated fees (standalone allocation retains its 0% default). For a partial rotation, the reserve is measured against total post-fee equity including frozen marks; frozen marks cannot fund orders. Explicit total capital includes those marks.
- The response guard checks frozen allocations against trade lines and separately reconciles capital, fees, and the reserve. No intent patterns, portfolio writes, schema changes, or deployment.
- Verification: 40 optimizer/rotation tests passed. A read-only run of the local tool against the reported case also validated the guarded partial reply and the post-fee budget without issuing any trade or message.
