from app.core.errors import AppError, ConflictError, NotFoundError


class InvalidBudgetPeriodError(AppError):
    status_code = 422
    code = "invalid_budget_period"
    message = "Periode budget tidak valid."


class BudgetNotFoundError(NotFoundError):
    code = "budget_not_found"
    message = "Budget tidak ditemukan."


class BudgetArchivedError(ConflictError):
    code = "budget_archived"
    message = "Budget sudah diarsipkan dan tidak bisa diubah."


class BudgetAlreadyArchivedError(ConflictError):
    code = "budget_already_archived"
    message = "Budget sudah diarsipkan."


class BudgetOverlapError(ConflictError):
    code = "budget_period_overlap"
    message = (
        "Periode budget tumpang tindih dengan budget lain untuk kategori "
        "yang sama."
    )


class CategoryNotBudgetableError(AppError):
    status_code = 422
    code = "category_not_budgetable"
    message = "Hanya kategori pengeluaran yang bisa dianggarkan."