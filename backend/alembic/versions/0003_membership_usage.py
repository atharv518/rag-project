"""Keep quota attribution unambiguous and protect the final admin."""

from alembic import op

revision = "0003_membership_usage"
down_revision = "0002_document_scope"


def _usage_keys(action: str) -> None:
    for column, parent in (("user_id", "users"), ("organization_id", "organizations")):
        name = f"usage_records_{column}_fkey"
        op.drop_constraint(name, "usage_records", type_="foreignkey")
        op.create_foreign_key(name, "usage_records", parent, [column], ["id"], ondelete=action)


def upgrade() -> None:
    op.create_check_constraint(
        "ck_usage_identity",
        "usage_records",
        "(user_id IS NOT NULL AND anonymous_identifier IS NULL) OR "
        "(user_id IS NULL AND organization_id IS NULL AND anonymous_identifier IS NOT NULL "
        "AND btrim(anonymous_identifier) <> '')",
    )
    _usage_keys("CASCADE")
    # A write serializes concurrent removals. Defer until commit so that transfers
    # and cascading deletes of the organization itself remain possible.
    op.execute("""
        CREATE FUNCTION public.nova_keep_admin() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            UPDATE public.organizations SET updated_at = now() WHERE id = OLD.organization_id;
            IF FOUND AND NOT EXISTS (
                SELECT FROM public.memberships
                WHERE organization_id = OLD.organization_id AND role = 'admin'
            ) THEN
                RAISE EXCEPTION 'Organization requires an admin successor'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER memberships_keep_admin
        AFTER UPDATE OR DELETE ON memberships
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (OLD.role = 'admin') EXECUTE FUNCTION public.nova_keep_admin()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER memberships_keep_admin ON memberships")
    op.execute("DROP FUNCTION public.nova_keep_admin()")
    _usage_keys("SET NULL")
    op.drop_constraint("ck_usage_identity", "usage_records", type_="check")
