from app.core.errors import AppError


class InvalidBudgetPeriodError(AppError):
    status_code = 422
    code = "invalid_budget_period"
    message = "Periode budget tidak valid."