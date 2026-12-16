"""unify member, guest, and walk-in event registrations

Revision ID: 20261216registrations
Revises: 20260924walkins
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261216registrations"
down_revision: Union[str, Sequence[str], None] = "20260924walkins"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_registrations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("attendee_name", sa.String(length=200), nullable=True),
        sa.Column("attendee_email", sa.String(length=320), nullable=True),
        sa.Column("ticket_code", sa.String(length=32), nullable=False),
        sa.Column("companion_names", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("answers", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("has_paid", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "source IN ('member', 'guest', 'walk_in')",
            name="ck_event_registrations_source",
        ),
        sa.CheckConstraint(
            "(source = 'member' AND user_id IS NOT NULL) OR "
            "(source = 'guest' AND attendee_name IS NOT NULL AND attendee_email IS NOT NULL) OR "
            "(source = 'walk_in' AND attendee_name IS NOT NULL)",
            name="ck_event_registrations_identity",
        ),
        sa.UniqueConstraint("ticket_code", name="uq_event_registrations_ticket_code"),
    )
    op.create_index("ix_event_registrations_event_id", "event_registrations", ["event_id"])
    op.create_index(
        "uq_event_registrations_event_user",
        "event_registrations",
        ["event_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_event_registrations_guest_email",
        "event_registrations",
        ["event_id", "attendee_email"],
        unique=True,
        postgresql_where=sa.text("source = 'guest'"),
    )

    op.execute(sa.text("""
        INSERT INTO event_registrations (
            event_id, source, user_id, ticket_code, companion_names,
            answers, has_paid, created_at
        )
        SELECT
            event_id, 'member', user_id, ticket_code, companion_names,
            '{}'::json, has_paid, created_at
        FROM event_rsvps
    """))
    op.execute(sa.text("""
        INSERT INTO event_registrations (
            event_id, source, attendee_name, attendee_email, ticket_code,
            companion_names, answers, has_paid, created_at
        )
        SELECT
            event_id, 'guest', attendee_name, lower(attendee_email), ticket_code,
            companion_names, answers, has_paid, created_at
        FROM guest_event_rsvps
    """))
    op.execute(sa.text("""
        INSERT INTO event_registrations (
            event_id, source, attendee_name, attendee_email, ticket_code,
            companion_names, answers, has_paid, created_at
        )
        SELECT
            event_id, 'walk_in', attendee_name, lower(attendee_email),
            'W' || upper(substr(md5('walk-in:' || id::text), 1, 11)),
            '[]'::json, '{}'::json, has_paid, created_at
        FROM event_walk_ins
    """))

    # Preserve the staff identity for historical walk-ins. A deleted staff
    # account leaves recorded_by_user_id NULL, so those rows use an explicit
    # migration sentinel instead of attributing admission to a real person.
    op.execute(sa.text("""
        INSERT INTO workspace_users (workspace_user_id, display_name)
        SELECT DISTINCT u.id, trim(u.first_name || ' ' || u.last_name)
        FROM event_walk_ins w
        JOIN users u ON u.id = w.recorded_by_user_id
        ON CONFLICT (workspace_user_id) DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO workspace_users (workspace_user_id, display_name)
        SELECT -1, 'Unknown staff (migrated)'
        WHERE EXISTS (
            SELECT 1 FROM event_walk_ins WHERE recorded_by_user_id IS NULL
        )
        ON CONFLICT (workspace_user_id) DO NOTHING
    """))

    op.create_table(
        "event_check_ins_new",
        sa.Column("registration_id", sa.Integer(), primary_key=True),
        sa.Column("workspace_user_id", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["registration_id"],
            ["event_registrations.id"],
            ondelete="CASCADE",
            name="fk_event_check_ins_registration",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_user_id"],
            ["workspace_users.workspace_user_id"],
            name="fk_event_check_ins_workspace_user",
        ),
        sa.CheckConstraint(
            "method IN ('qr', 'manual')",
            name="ck_event_check_ins_method",
        ),
    )
    op.execute(sa.text("""
        INSERT INTO event_check_ins_new (
            registration_id, workspace_user_id, method, checked_in_at
        )
        SELECT DISTINCT ON (r.id)
            r.id, c.workspace_user_id, c.method, c.checked_in_at
        FROM event_check_ins c
        JOIN event_registrations r ON r.ticket_code = c.ticket_code
        ORDER BY r.id, c.checked_in_at ASC
    """))
    op.execute(sa.text("""
        INSERT INTO event_check_ins_new (
            registration_id, workspace_user_id, method, checked_in_at
        )
        SELECT
            r.id,
            coalesce(w.recorded_by_user_id, -1),
            'manual',
            w.checked_in_at
        FROM event_walk_ins w
        JOIN event_registrations r
          ON r.source = 'walk_in'
         AND r.ticket_code = 'W' || upper(substr(md5('walk-in:' || w.id::text), 1, 11))
        WHERE NOT EXISTS (
            SELECT 1
            FROM event_check_ins_new c
            WHERE c.registration_id = r.id
        )
    """))

    # Abort before dropping legacy tables if any row was lost or duplicated.
    op.execute(sa.text("""
        DO $$
        DECLARE
            expected_registrations bigint;
            migrated_registrations bigint;
            expected_check_ins bigint;
            migrated_check_ins bigint;
        BEGIN
            SELECT
                (SELECT count(*) FROM event_rsvps)
                + (SELECT count(*) FROM guest_event_rsvps)
                + (SELECT count(*) FROM event_walk_ins)
            INTO expected_registrations;
            SELECT count(*) FROM event_registrations INTO migrated_registrations;

            SELECT
                (
                    SELECT count(DISTINCT r.id)
                    FROM event_check_ins c
                    JOIN event_registrations r ON r.ticket_code = c.ticket_code
                )
                + (
                    SELECT count(*)
                    FROM event_walk_ins w
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM event_check_ins c
                        WHERE c.ticket_code =
                            'W' || upper(substr(md5('walk-in:' || w.id::text), 1, 11))
                    )
                )
            INTO expected_check_ins;
            SELECT count(*) FROM event_check_ins_new INTO migrated_check_ins;

            IF expected_registrations <> migrated_registrations THEN
                RAISE EXCEPTION 'registration migration count mismatch: expected %, got %',
                    expected_registrations, migrated_registrations;
            END IF;
            IF expected_check_ins <> migrated_check_ins THEN
                RAISE EXCEPTION 'check-in migration count mismatch: expected %, got %',
                    expected_check_ins, migrated_check_ins;
            END IF;
        END $$;
    """))

    op.drop_table("event_check_ins")
    op.rename_table("event_check_ins_new", "event_check_ins")
    op.drop_table("event_walk_ins")
    op.drop_table("guest_event_rsvps")
    op.drop_table("event_rsvps")


def downgrade() -> None:
    op.create_table(
        "event_rsvps",
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("ticket_code", sa.String(), nullable=False),
        sa.Column("companion_names", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("has_paid", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", "user_id"),
        sa.UniqueConstraint("ticket_code"),
    )
    op.create_table(
        "guest_event_rsvps",
        sa.Column("ticket_code", sa.String(length=32), primary_key=True),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("attendee_name", sa.String(length=200), nullable=False),
        sa.Column("attendee_email", sa.String(length=320), nullable=False),
        sa.Column("companion_names", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("answers", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("has_paid", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_guest_event_rsvps_event_id", "guest_event_rsvps", ["event_id"])
    op.create_index("ix_guest_event_rsvps_attendee_email", "guest_event_rsvps", ["attendee_email"])
    op.create_index("uq_guest_event_rsvp_email", "guest_event_rsvps", ["event_id", "attendee_email"], unique=True)
    op.create_table(
        "event_walk_ins",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("attendee_name", sa.String(length=160), nullable=False),
        sa.Column("attendee_email", sa.String(length=320), nullable=True),
        sa.Column("recorded_by_user_id", sa.Integer(), nullable=True),
        sa.Column("has_paid", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recorded_by_user_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_event_walk_ins_event_id", "event_walk_ins", ["event_id"])

    op.execute(sa.text("""
        INSERT INTO event_rsvps (
            event_id, user_id, ticket_code, companion_names, has_paid, created_at
        )
        SELECT event_id, user_id, ticket_code, companion_names, has_paid, created_at
        FROM event_registrations
        WHERE source = 'member'
    """))
    op.execute(sa.text("""
        INSERT INTO guest_event_rsvps (
            ticket_code, event_id, attendee_name, attendee_email,
            companion_names, answers, has_paid, created_at
        )
        SELECT ticket_code, event_id, attendee_name, attendee_email,
               companion_names, answers, has_paid, created_at
        FROM event_registrations
        WHERE source = 'guest'
    """))
    op.execute(sa.text("""
        INSERT INTO event_walk_ins (
            id, event_id, attendee_name, attendee_email, recorded_by_user_id,
            has_paid, created_at, checked_in_at
        )
        SELECT
            r.id, r.event_id, r.attendee_name, r.attendee_email,
            CASE WHEN c.workspace_user_id > 0 THEN c.workspace_user_id ELSE NULL END,
            r.has_paid, r.created_at, c.checked_in_at
        FROM event_registrations r
        JOIN event_check_ins c ON c.registration_id = r.id
        WHERE r.source = 'walk_in'
    """))
    op.execute(sa.text("""
        SELECT setval(
            pg_get_serial_sequence('event_walk_ins', 'id'),
            coalesce((SELECT max(id) FROM event_walk_ins), 1),
            EXISTS (SELECT 1 FROM event_walk_ins)
        )
    """))

    op.create_table(
        "event_check_ins_old",
        sa.Column("ticket_code", sa.String(), primary_key=True),
        sa.Column("workspace_user_id", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["workspace_user_id"], ["workspace_users.workspace_user_id"]),
        sa.CheckConstraint("method IN ('qr', 'manual')", name="ck_event_check_ins_old_method"),
    )
    op.execute(sa.text("""
        INSERT INTO event_check_ins_old (
            ticket_code, workspace_user_id, method, checked_in_at
        )
        SELECT r.ticket_code, c.workspace_user_id, c.method, c.checked_in_at
        FROM event_check_ins c
        JOIN event_registrations r ON r.id = c.registration_id
        WHERE r.source IN ('member', 'guest')
    """))

    op.drop_table("event_check_ins")
    op.rename_table("event_check_ins_old", "event_check_ins")
    op.drop_table("event_registrations")
