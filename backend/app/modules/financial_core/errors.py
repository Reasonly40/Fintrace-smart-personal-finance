from app.core.errors import AppError, ConflictError, NotFoundError


class TransactionNotFoundError(NotFoundError):
    code = "transaction_not_found"
    message = "Transaksi tidak ditemukan."


class TransactionNotDraftError(ConflictError):
    code = "transaction_not_draft"
    message = "Hanya transaksi DRAFT yang bisa diposting."


class WalletNotActiveError(ConflictError):
    code = "wallet_not_active"
    message = "Wallet tidak aktif dan tidak menerima transaksi."


class InsufficientBalanceError(ConflictError):
    code = "insufficient_balance"
    message = "Saldo wallet tidak cukup."


class OpeningBalanceNotAllowedError(ConflictError):
    code = "opening_balance_not_allowed"
    message = "Saldo awal hanya boleh dicatat saat wallet baru diinisialisasi."


class UnsupportedTransactionTypeError(AppError):
    status_code = 422
    code = "unsupported_transaction_type"
    message = "Tipe transaksi ini belum didukung."


class InvalidAmountError(AppError):
    status_code = 422
    code = "invalid_amount"
    message = "Nominal harus bilangan bulat positif."


class JournalError(AppError):
    """Pelanggaran invariant jurnal; berarti ada bug, bukan salah input."""

    status_code = 500
    code = "journal_error"
    message = "Jurnal tidak valid."

class InvalidDateRangeError(AppError):
    status_code = 422
    code = "invalid_date_range"
    message = "Rentang waktu tidak valid."

class SameWalletTransferError(AppError):
    status_code = 422
    code = "transfer_same_wallet"
    message = "Wallet asal dan tujuan transfer tidak boleh sama."


class InvalidTransactionShapeError(AppError):
    status_code = 422
    code = "invalid_wallet_fields"
    message = (
        "Kombinasi wallet_id, from_wallet_id, dan to_wallet_id tidak sesuai "
        "dengan tipe transaksi."
    )


class TransactionNotPostedError(ConflictError):
    code = "transaction_not_posted"
    message = "Hanya transaksi POSTED yang bisa direversal."


class TransactionAlreadyReversedError(ConflictError):
    code = "transaction_already_reversed"
    message = "Transaksi ini sudah pernah direversal."


class ReversalNotAllowedError(ConflictError):
    code = "reversal_not_allowed"
    message = "Transaksi reversal tidak bisa direversal lagi."


class CategoryRequiredError(AppError):
    status_code = 422
    code = "category_required"
    message = "Pengeluaran wajib memiliki kategori."


class CategoryNotAllowedError(AppError):
    status_code = 422
    code = "category_not_allowed"
    message = "Tipe transaksi ini tidak memakai kategori."


class CategoryTypeMismatchError(AppError):
    status_code = 422
    code = "category_type_mismatch"
    message = "Tipe kategori tidak sesuai dengan tipe transaksi."


class TransactionReversedError(ConflictError):
    code = "transaction_reversed"
    message = "Transaksi yang sudah direversal tidak bisa diubah."


class ReversalNotEditableError(ConflictError):
    code = "reversal_not_editable"
    message = "Transaksi reversal tidak bisa diubah."