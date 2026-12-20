"""content: drives, interviews, questions, facts, slots, slot evaluators

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "drives",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("default_duration_minutes", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('main', 'remedial', 'backup')", name=op.f("ck_drives_kind_valid")
        ),
        sa.CheckConstraint("ends_on >= starts_on", name=op.f("ck_drives_dates_valid")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["orgs.id"], name=op.f("fk_drives_org_id_orgs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drives")),
    )
    op.create_index("ix_drives_org_id_starts_on", "drives", ["org_id", "starts_on"])

    op.create_table(
        "interviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("drive_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("role_title", sa.String(length=200), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.Column("question_count", sa.Integer(), nullable=True),
        sa.Column("retries_max", sa.Integer(), nullable=False),
        sa.Column("think_policy", sa.String(length=12), nullable=False),
        sa.Column("think_seconds_fixed", sa.Integer(), nullable=True),
        sa.Column("interviewer_name", sa.String(length=40), nullable=False),
        sa.Column("persona", sa.Text(), nullable=False),
        sa.Column("intro", sa.Text(), nullable=False),
        sa.Column("outro", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'published')", name=op.f("ck_interviews_status_valid")
        ),
        sa.CheckConstraint(
            "scope IN ('session', 'day')", name=op.f("ck_interviews_scope_valid")
        ),
        sa.CheckConstraint(
            "think_policy IN ('difficulty', 'fixed')",
            name=op.f("ck_interviews_think_policy_valid"),
        ),
        sa.CheckConstraint(
            "mode IN ('manual', 'document', 'qa_sheet')",
            name=op.f("ck_interviews_mode_valid"),
        ),
        sa.CheckConstraint(
            "(scope = 'session' AND day IS NULL) OR (scope = 'day' AND day IS NOT NULL)",
            name=op.f("ck_interviews_day_matches_scope"),
        ),
        sa.ForeignKeyConstraint(
            ["drive_id"], ["drives.id"], name=op.f("fk_interviews_drive_id_drives")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["orgs.id"], name=op.f("fk_interviews_org_id_orgs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interviews")),
    )
    op.create_index("ix_interviews_drive_id", "interviews", ["drive_id"])
    op.create_index("ix_interviews_org_id_status", "interviews", ["org_id", "status"])

    op.create_table(
        "questions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=True),
        sa.Column("rubric_json", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.String(length=10), nullable=False),
        sa.Column("think_seconds", sa.Integer(), nullable=True),
        sa.Column("est_seconds", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("optional", sa.Boolean(), nullable=False),
        sa.Column("max_probes", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.CheckConstraint(
            "difficulty IN ('intro', 'easy', 'medium', 'hard')",
            name=op.f("ck_questions_difficulty_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_questions_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_questions")),
    )
    op.create_index(
        "ix_questions_interview_id_position", "questions", ["interview_id", "position"]
    )

    op.create_table(
        "facts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("topic", sa.String(length=120), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_facts_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facts")),
    )
    op.create_index(
        "ux_facts_interview_topic", "facts", ["interview_id", "topic"], unique=True
    )

    op.create_table(
        "slots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.DateTime(), nullable=False),
        sa.Column("window_end", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('scheduled', 'cancelled', 'completed', 'missed')",
            name=op.f("ck_slots_status_valid"),
        ),
        sa.CheckConstraint(
            "window_end > window_start", name=op.f("ck_slots_window_valid")
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["users.id"],
            name=op.f("fk_slots_candidate_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_slots_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_slots_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["orgs.id"], name=op.f("fk_slots_org_id_orgs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slots")),
    )
    op.create_index(
        "ux_slots_interview_candidate",
        "slots",
        ["interview_id", "candidate_id"],
        unique=True,
    )
    op.create_index(
        "ix_slots_candidate_id_window_start", "slots", ["candidate_id", "window_start"]
    )

    op.create_table(
        "slot_evaluators",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slot_id", sa.Integer(), nullable=False),
        sa.Column("evaluator_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["evaluator_id"],
            ["users.id"],
            name=op.f("fk_slot_evaluators_evaluator_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            ["slots.id"],
            name=op.f("fk_slot_evaluators_slot_id_slots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slot_evaluators")),
    )
    op.create_index(
        "ux_slot_evaluators_slot_evaluator",
        "slot_evaluators",
        ["slot_id", "evaluator_id"],
        unique=True,
    )
    op.create_index(
        "ix_slot_evaluators_evaluator_id", "slot_evaluators", ["evaluator_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_slot_evaluators_evaluator_id", table_name="slot_evaluators")
    op.drop_index("ux_slot_evaluators_slot_evaluator", table_name="slot_evaluators")
    op.drop_table("slot_evaluators")
    op.drop_index("ix_slots_candidate_id_window_start", table_name="slots")
    op.drop_index("ux_slots_interview_candidate", table_name="slots")
    op.drop_table("slots")
    op.drop_index("ux_facts_interview_topic", table_name="facts")
    op.drop_table("facts")
    op.drop_index("ix_questions_interview_id_position", table_name="questions")
    op.drop_table("questions")
    op.drop_index("ix_interviews_org_id_status", table_name="interviews")
    op.drop_index("ix_interviews_drive_id", table_name="interviews")
    op.drop_table("interviews")
    op.drop_index("ix_drives_org_id_starts_on", table_name="drives")
    op.drop_table("drives")
