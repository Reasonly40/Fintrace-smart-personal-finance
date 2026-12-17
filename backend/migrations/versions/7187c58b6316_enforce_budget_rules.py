"""enforce budget rules

Revision ID: 7187c58b6316
Revises: 0131443762ea
Create Date: 2026-12-17 09:27:19.547295

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7187c58b6316'
down_revision: Union[str, Sequence[str], None] = '0131443762ea'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    """Upgrade schema."""
    op.execute(PROTECT_BUDGET_PERIOD)
    op.execute(TRIGGER_PROTECT_PERIOD)
    op.execute(ENFORCE_BUDGET_CATEGORY)
    op.execute(TRIGGER_BUDGET_CATEGORY)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER trg_budget_categories_rules ON budget_categories")
    op.execute("DROP TRIGGER trg_budgets_protect_period ON budgets")
    op.execute("DROP FUNCTION enforce_budget_category()")
    op.execute("DROP FUNCTION protect_budget_period()")


PROTECT_BUDGET_PERIOD = """
CREATE FUNCTION protect_budget_period() RETURNS trigger AS $$
BEGIN
    IF NEW.user_id <> OLD.user_id
       OR NEW.period_type <> OLD.period_type
       OR NEW.start_date <> OLD.start_date
       OR NEW.end_date <> OLD.end_date
       OR NEW.currency <> OLD.currency THEN
        RAISE EXCEPTION 'budget period cannot be changed'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.status = 'ARCHIVED' AND NEW.status <> 'ARCHIVED' THEN
        RAISE EXCEPTION 'an archived budget cannot be reactivated'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

TRIGGER_PROTECT_PERIOD = """
CREATE TRIGGER trg_budgets_protect_period
BEFORE UPDATE ON budgets
FOR EACH ROW EXECUTE FUNCTION protect_budget_period()
"""

ENFORCE_BUDGET_CATEGORY = """
CREATE FUNCTION enforce_budget_category() RETURNS trigger AS $$
DECLARE
    cat_user uuid;
    cat_type text;
    cat_active boolean;
    b_start date;
    b_end date;
    b_status text;
BEGIN
    SELECT user_id, category_type, is_active
      INTO cat_user, cat_type, cat_active
      FROM categories
     WHERE id = NEW.category_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'category does not exist' USING ERRCODE = '23503';
    END IF;
    IF cat_user IS NOT NULL AND cat_user <> NEW.user_id THEN
        RAISE EXCEPTION 'category belongs to another user'
            USING ERRCODE = '23514';
    END IF;
    IF cat_type <> 'EXPENSE' THEN
        RAISE EXCEPTION 'only expense categories can be budgeted'
            USING ERRCODE = '23514';
    END IF;
    IF NOT cat_active THEN
        RAISE EXCEPTION 'archived categories cannot be newly budgeted'
            USING ERRCODE = '23514';
    END IF;

    SELECT start_date, end_date, status
      INTO b_start, b_end, b_status
      FROM budgets
     WHERE id = NEW.budget_id;
    IF b_status IS NOT NULL AND b_status <> 'ACTIVE' THEN
        RAISE EXCEPTION 'categories cannot be added to an archived budget'
            USING ERRCODE = '23514';
    END IF;

    -- Serialkan pembuatan bersamaan untuk (user, kategori) yang sama
    PERFORM pg_advisory_xact_lock(
        hashtextextended(concat_ws('/', NEW.user_id, NEW.category_id), 0)
    );

    IF EXISTS (
        SELECT 1
          FROM budget_categories bc
          JOIN budgets b ON b.id = bc.budget_id
         WHERE bc.user_id = NEW.user_id
           AND bc.category_id = NEW.category_id
           AND bc.id <> NEW.id
           AND b.status = 'ACTIVE'
           AND b.start_date <= b_end
           AND b.end_date >= b_start
    ) THEN
        RAISE EXCEPTION 'budget periods overlap for this category'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

TRIGGER_BUDGET_CATEGORY = """
CREATE TRIGGER trg_budget_categories_rules
BEFORE INSERT OR UPDATE OF category_id, budget_id ON budget_categories
FOR EACH ROW EXECUTE FUNCTION enforce_budget_category()
"""