"""Financial Freedom (Phase 5d slice 2): cases calculated by hand. Four years from
2030-01-01 to 2034-01-01 are exactly 1461 days = 4.0 years of 365.25 days."""

from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.freedom import FreedomInputs, Holding, freedom, paces, share_out
from money_man.models.account import AccountSide
from money_man.services.freedom import (
    FreedomSettings,
    freedom_view,
    load_settings,
    save_settings,
)

TODAY, TARGET, RETIREMENT = date(2030, 1, 1), date(2033, 12, 31), date(2034, 1, 1)


def inputs(*holdings: Holding, **kwargs) -> FreedomInputs:
    values = dict(
        today=TODAY,
        target=TARGET,
        retirement=RETIREMENT,
        spending_minor=40_000_00,
        pension_minor=0,
        withdrawal_rate=0.04,
        inflation=0.0,
        salary_growth=0.0,
        holdings=holdings,
    )
    values.update(kwargs)
    return FreedomInputs(**values)  # type: ignore[arg-type]


def test_need_is_spending_less_pension_raised_by_inflation_over_the_withdrawal_rate() -> None:
    # (50'000 - 10'000) x 1.02^4 / 4 % = 40'000 x 1.08243216 / 0.04 = 1'082'432.16;
    # in today's francs 1'000'000.
    result = freedom(
        inputs(
            Holding("a", "A", 100_000_00, 0.05),
            spending_minor=50_000_00,
            pension_minor=10_000_00,
            inflation=0.02,
        )
    )
    assert result.need_minor == 1_082_432_16
    assert result.need_today_minor == 1_000_000_00
    assert result.spending_at_retirement_minor == 54_121_61  # 50'000 x 1.08243216


def test_needed_grows_each_account_at_its_own_rate() -> None:
    # Need 1'000'000 in 4 years. Half at 0 %, half at 10 %: 1'000'000 / (0.5 + 0.5 x 1.1^4)
    # = 1'000'000 / 1.23205 = 811'655.37. A blended 5 % would ask 822'702.47: more.
    result = freedom(inputs(Holding("a", "A", 50_000_00, 0.0), Holding("b", "B", 50_000_00, 0.10)))
    assert result.today.needed_minor == 811_655_37
    assert result.today.projected_minor == 100_000_00
    assert result.mix_return == pytest.approx(0.05, abs=0.01)


def test_mandatory_contributions_after_freedom_reduce_what_is_needed() -> None:
    # 10'000 a year for 4 years at 0 % and no raise: 40'000 at retirement.
    holding = Holding("p", "Pension", 100_000_00, 0.0, 10_000_00, 10_000_00)
    assert freedom(inputs(holding)).today.needed_minor == 960_000_00
    assert freedom(inputs(holding, count_mandatory=False)).today.needed_minor == 1_000_000_00


def test_reached_on_the_first_year_end_above_the_need() -> None:
    # 900'000 at 0 % + 50'000 a year: 949'829 at the end of 2030 (364 days), 999'829 at the
    # end of 2031, 1'049'829 at the end of 2032: reached then, a year before the target.
    result = freedom(inputs(Holding("a", "A", 900_000_00, 0.0, 50_000_00)))
    assert result.reached == date(2032, 12, 31)
    assert result.gap_minor > 0 and result.extra_per_year_minor == 0
    assert freedom(inputs(Holding("a", "A", 1_000_000_00, 0.0))).reached == TODAY


def test_behind_the_extra_per_year_closes_the_gap_by_the_target() -> None:
    # 600'000 at 0 %: 400'000 short at the target; spread over the 1460 days to it.
    result = freedom(inputs(Holding("a", "A", 600_000_00, 0.0)))
    assert result.gap_minor == -400_000_00
    assert result.reached == RETIREMENT or result.reached is None
    assert result.extra_per_year_minor == round(400_000_00 / (1460 / 365.25))


def test_a_sale_is_taken_from_the_other_accounts_voluntary_money_in() -> None:
    holdings = [
        Holding("a", "A", 0, 0.0, 30_000_00),
        Holding("b", "Shares", 0, 0.0, -10_000_00),
        Holding("c", "Pension", 0, 0.0, 20_000_00, 20_000_00),
    ]
    assert paces(holdings) == [20_000_00, 0, 20_000_00]


def test_a_years_money_is_shared_out() -> None:
    holdings = [
        Holding("p", "Pension", 0, 0.0, 10_000_00, 10_000_00),
        Holding("3a", "Pillar 3a", 0, 0.0, 5_000_00),
        Holding("a", "A", 0, 0.0, 6_000_00),
        Holding("b", "B", 0, 0.0, 2_000_00),
    ]
    orders = [0, 5_000_00, 0, 0]
    # 23'000: 10'000 + 5'000, and 8'000 left split 3 to 1.
    assert share_out(holdings, 23_000_00, orders) == [10_000_00, 5_000_00, 6_000_00, 2_000_00]
    assert share_out(holdings, 12_000_00, orders) == [10_000_00, 2_000_00, 0, 0]
    assert share_out(holdings, 5_000_00, orders) == [10_000_00, 0, 0, 0]  # still compulsory
    saver = [Holding("a", "A", 300_00, 0.0), Holding("b", "B", 100_00, 0.0)]
    assert share_out(saver, 40_00, [0, 0]) == [30_00, 10_00]  # like the balances


def test_the_money_in_of_a_known_year_replaces_the_pace() -> None:
    # 10'000 a year, but 0 known for 2031: 9'966 less at the end of 2031 and after.
    holding = Holding("a", "A", 100_000_00, 0.0, 10_000_00)
    pace = freedom(inputs(holding))
    known = freedom(inputs(holding, money_in={2031: [0.0]}))
    assert known.path[1] == pace.path[1]
    year = round(10_000_00 * 365 / 365.25)
    for i in (2, 3):
        assert pace.path[i].projected_minor - known.path[i].projected_minor == pytest.approx(
            year, abs=1
        )


def test_settings_stay_in_the_database_and_give_the_retirement_month(tmp_path: Path) -> None:
    settings = FreedomSettings(birth_date=date(1990, 3, 15), avs_monthly_minor=2_000_00)
    assert settings.retirement() == date(2055, 4, 1)  # the month after the 65th birthday
    assert settings.avs_yearly_minor == 24_000_00
    assert FreedomSettings.from_json(settings.to_json()) == settings
    assert settings.target(date(2026, 12, 21)) == date(2033, 12, 31)
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        assert freedom_view(repo, date(2026, 12, 21)) is None  # no birth date yet
        save_settings(repo, settings)
        assert load_settings(repo) == settings
        with pytest.raises(ValueError):
            save_settings(repo, FreedomSettings(withdrawal_rate=0))
        account = repo.create_account(
            "Pillar 3a", AccountSide.ASSET, "retirement", "Retirement Accounts"
        )
        repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking Accounts")
        repo.set_balance(date(2026, 11, 30), account, 50_000_00)
        view = freedom_view(repo, date(2026, 12, 21))
        assert view is not None and [h[0] for h in view.holdings] == ["Pillar 3a"]
        assert [r.name for r in view.results] == ["Pessimistic", "Baseline", "Optimistic"]
        assert view.baseline.inputs.retirement == date(2055, 4, 1)
