"""Alembic environment.

URL دیتابیس از تنظیمات برنامه (`backend.core.config`) خوانده می‌شود، نه از
فایل ini — تا Secrets داخل Git قرار نگیرد (Rule 7).
"""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from backend.core.config import get_settings
from backend.database import models as _models  # noqa: F401 — ثبت مدل‌ها
from backend.database import sqlite_policy
from backend.database.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# URL از تنظیمات برنامه
config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        # SQLite has no ALTER for most constraints; autogenerate should emit
        # batch operations so a fresh local database can be built.
        render_as_batch=url.startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = config.get_main_option("sqlalchemy.url")
    connect_args = (
        {"connect_timeout": 10} if url.startswith("postgresql") else {}
    )
    sqlite_policy.install()
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )
    sqlite_policy.disable_for_migration(connectable)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
