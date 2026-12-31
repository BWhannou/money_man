"""Operations that combine storage and calculations, shared by the app and the CLI.

One module per area. Import from the module itself (``from money_man.services.investments
import ...``), never through this package, so each caller's dependencies show.

Modules only import from the layers below them, so there is no cycle:

1. ``balances``, ``flows``: the balance sheet's values; estimated flows, month summary.
2. ``investments`` (portfolios, equity plan), ``real_estate``, ``cash_projection``.
3. ``cash_flow``, ``monthly_update``, ``structure`` (Overview), ``employer_risk``.
4. ``forecast``: the forecast and goals, on top of everything.
"""
