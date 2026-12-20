from datetime import date

from backoffice import rules as R


def test_payment_moves_to_previous_business_day_at_year_end():
    assert R.previous_business_day(date(2026, 12, 31)) == date(2026, 12, 30)


def test_payment_on_weekday_stays():
    assert R.previous_business_day(date(2026, 12, 28)) == date(2026, 12, 28)


def test_tax_deadline_skips_sunday_and_coming_of_age_day():
    # 2027年1月10日は日曜、11日は成人の日
    assert R.next_tax_business_day(date(2027, 1, 10)) == date(2027, 1, 12)


def test_withholding_up_to_one_million():
    assert R.withholding_tax(200_000) == 20_420
    assert R.withholding_tax(150_000) == 15_315


def test_withholding_over_one_million():
    # 国税庁の例：150万円の原稿料 → 204,200円
    assert R.withholding_tax(1_500_000) == 204_200


def test_transitional_ratio_by_period():
    assert R.transitional_ratio_percent(date(2026, 9, 30)) == 80
    assert R.transitional_ratio_percent(date(2026, 11, 25)) == 70
    assert R.transitional_ratio_percent(date(2028, 10, 1)) == 50
    assert R.transitional_ratio_percent(date(2031, 10, 1)) == 0
