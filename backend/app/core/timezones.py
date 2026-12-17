from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

# Default untuk akun lokal awal (Decision Log, bagian 26 dokumen)
DEFAULT_TIMEZONE = "Asia/Makassar"


@cache
def _known() -> frozenset[str]:
    return frozenset(available_timezones())


def is_valid_timezone(name: str) -> bool:
    """True hanya untuk nama zona IANA yang dikenal, misalnya Asia/Makassar."""
    return name in _known()


def get_zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)

def date_range_to_utc(
    start: date, end_inclusive: date, tz_name: str
) -> tuple[datetime, datetime]:
    """Rentang tanggal kalender lokal menjadi [awal, akhir) dalam UTC.

    Tengah malam lokal dihitung di zona waktu pengguna, jadi hari dengan
    pergantian waktu musim panas (23 atau 25 jam) ditangani dengan benar."""
    zone = get_zone(tz_name)
    begin = datetime.combine(start, time.min, tzinfo=zone).astimezone(UTC)
    finish = datetime.combine(
        end_inclusive + timedelta(days=1), time.min, tzinfo=zone
    ).astimezone(UTC)
    return begin, finish