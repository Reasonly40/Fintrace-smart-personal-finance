from app.modules.budget.enums import ProgressStatus

# Ambang peringatan: persentase pemakaian yang mulai ditandai WARNING
WARNING_PERCENT = 80


def percent_used(spent: int, limit: int) -> int:
    """Persentase pemakaian, dibulatkan ke bawah. Bilangan bulat saja,
    tanpa float. `limit` selalu positif (dijaga constraint database)."""
    return spent * 100 // limit


def progress_status(spent: int, limit: int) -> ProgressStatus:
    if spent > limit:
        return ProgressStatus.EXCEEDED
    if spent * 100 >= limit * WARNING_PERCENT:
        return ProgressStatus.WARNING
    return ProgressStatus.ON_TRACK