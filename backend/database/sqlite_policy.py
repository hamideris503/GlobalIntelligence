"""سیاست اتصال SQLite: اجرای واقعی Foreign Keyها در همهٔ Connectionها.

**مسئله (تأییدشده ۲۰۲۶-۱۱-۲۶):** SQLite به‌صورت پیش‌فرض ``PRAGMA foreign_keys=0``
دارد، یعنی ``REFERENCES`` و ``ON DELETE RESTRICT/CASCADE/SET NULL`` موجود در
Schema **اجرا نمی‌شدند**. نوشتن قید در DDL کافی نیست؛ هر اتصال باید آن را روشن کند.

**راه‌حل:** یک شنوندهٔ ``connect`` در سطح کلاس ``Engine`` که تنها روی
``sqlite3.Connection``ها عمل می‌کند. چون در سطح کلاس ثبت می‌شود، هیچ Engine تازه‌ای
(Engine برنامه، Engine تست، Engine موقت) نمی‌تواند بی‌آنکه سیاست را بگیرد ساخته
شود — به شرطی که این ماژول پیش از ساخت Engine import شده باشد؛ ``session.py``
همین کار را در زمان import انجام می‌دهد و ``db/migrations/env.py`` هم صریحاً.

**چرا در زمان connect و نه در Session؟** ``PRAGMA foreign_keys`` داخل یک
Transaction فعال **بی‌اثر** است و بی‌صدا نادیده گرفته می‌شود. زمان ``connect``
تنها نقطه‌ای است که DBAPI Connection تازه است و هیچ تراکنشی باز نشده است.
با درایور ``pysqlite`` نیازی به دست‌کاری ``autocommit``/``isolation_level`` نیست:
``PRAGMA`` پیش از هر DML اجرا می‌شود و pysqlite برای آن تراکنش ضمنی باز نمی‌کند.

**شکست خاموش ممنوع:** پس از اجرا مقدار خوانده و بررسی می‌شود؛ اگر ۱ نباشد
``RuntimeError`` با پیام روشن بالا می‌رود (نه لاگ و ادامهٔ کار).

**BUSY-001 (۲۰۲۶-۱۱-۲۶) — ``PRAGMA busy_timeout``:** در سه رخداد واقعی
(۱۱/۱۶–۱۱/۱۷، ۱۲ بار) نوشتنِ هم‌زمان روی SQLite با ``database is locked`` شکست
خورد. پیش‌فرض DBAPI پنج ثانیه است و هیچ‌جای پروژه آن را صریح تنظیم نمی‌کرد.
اکنون ``busy_timeout_ms()`` مقدار را از تنظیمات مرکزی
(``sqlite_busy_timeout_ms``) می‌خواند و روی **هر** Connection — هم مسیر
SQLAlchemy (``_apply``) و هم مسیر مستقیم (``connect``/``connect_readonly``) —
اعمال می‌شود؛ مقدار پس از اعمال دوباره خوانده و با مقدار درخواستی مقایسه
می‌شود (همان سیاست «شکست خاموش ممنوع»). ``journal_mode`` عمداً دست‌نخورده و
``delete`` می‌ماند (تصمیم مالک: مهاجرت به WAL در این مأموریت انجام نمی‌شود).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import Engine

_PRAGMA = "PRAGMA foreign_keys=ON"
_READ = "PRAGMA foreign_keys"
_QUERY_ONLY = "PRAGMA query_only=ON"
_BUSY_READ = "PRAGMA busy_timeout"

#: پیش‌فرض امن وقتی تنظیمات در دسترس نیست (اسکریپت مستقل، Alembic، تست).
#: ۱۰ ثانیه: بلندتر از بلندترین نوشتنِ شناخته‌شدهٔ tick (چند ثانیه) و کوتاه‌تر از
#: آستانه‌ای که یک درخواست HTTP را عملاً قفل می‌کند.
DEFAULT_BUSY_TIMEOUT_MS = 10_000

#: نام کلید ``connection_record.info`` برای قابل‌ردیابی بودن اعمال سیاست.
INFO_KEY = "gi_sqlite_foreign_keys"
BUSY_TIMEOUT_INFO_KEY = "gi_sqlite_busy_timeout_ms"

_installed = False


def _read_state(connection: sqlite3.Connection) -> int:
    """مقدار فعلی ``PRAGMA foreign_keys``؛ ۰ اگر ردیفی برنگردد."""
    cursor = connection.execute(_READ)
    try:
        row = cursor.fetchone()
    finally:
        cursor.close()
    return int(row[0]) if row else 0


def busy_timeout_ms() -> int:
    """مقدار مؤثر ``PRAGMA busy_timeout`` (میلی‌ثانیه) از تنظیمات مرکزی.

    خواندن تنظیمات اینجا عمدی و lazy است: ``sqlite_policy`` هم از اسکریپت‌های
    مستقل (بکاپ/بازرسی) و هم از Alembic import می‌شود، پس نباید در زمان import
    به ``.env`` یا ``Settings`` وابسته شود. هر خطای خواندن/اعتبارسنجی به
    پیش‌فرض امن برمی‌گردد و هرگز باعث شکست اتصال نمی‌شود.
    """
    try:
        from backend.core.config import get_settings

        value = int(getattr(get_settings(), "sqlite_busy_timeout_ms", DEFAULT_BUSY_TIMEOUT_MS))
    except Exception:  # noqa: BLE001 — اسکریپت مستقل بدون .env هم باید کار کند
        return DEFAULT_BUSY_TIMEOUT_MS
    return value if value > 0 else DEFAULT_BUSY_TIMEOUT_MS


def _read_busy_timeout(connection: sqlite3.Connection) -> int:
    """مقدار فعلی ``PRAGMA busy_timeout``؛ ۰ اگر ردیفی برنگردد."""
    cursor = connection.execute(_BUSY_READ)
    try:
        row = cursor.fetchone()
    finally:
        cursor.close()
    return int(row[0]) if row else 0


def _apply_busy_timeout(connection: sqlite3.Connection) -> int:
    """busy timeout را روی یک Connection خام تنظیم و **تأیید** می‌کند.

    مقدار واقعی پس از ``PRAGMA`` خوانده می‌شود؛ ناسازگاری یعنی سیاست اعمال نشده
    و همان‌جا ``RuntimeError`` با پیام روشن بالا می‌رود (نه ادامهٔ کار با
    پیش‌فرض پنج‌ثانیه‌ای پنهان).
    """
    wanted = busy_timeout_ms()
    connection.execute(f"PRAGMA busy_timeout={wanted}").close()
    actual = _read_busy_timeout(connection)
    if actual != wanted:
        raise RuntimeError(
            "SQLite busy_timeout could not be applied: "
            f"requested {wanted} ms, connection reports {actual!r} ms. "
            "Refusing to continue with an unknown lock-wait policy."
        )
    return actual


def _enable(connection: sqlite3.Connection) -> None:
    """FK را روی یک Connection خام روشن و **تأیید** می‌کند؛ در شکست می‌شکند.

    تنها جای پروژه که ``PRAGMA foreign_keys=ON`` نوشته می‌شود همین‌جاست:
    مسیر SQLAlchemy از ``_apply`` و مسیر مستقیم ``sqlite3`` از ``connect``.
    """
    # `PRAGMA foreign_keys=ON` یک setter است و هیچ ردیفی برنمی‌گرداند؛ مقدار
    # باید با یک دستور خواندن جداگانه سنجیده شود.
    connection.execute(_PRAGMA).close()
    state = _read_state(connection)
    if state != 1:
        raise RuntimeError(
            "SQLite FOREIGN KEY enforcement could not be enabled: "
            f"`{_PRAGMA}` returned {state!r}. Refusing to continue with "
            "referential integrity disabled."
        )


def _apply(dbapi_connection, connection_record) -> None:  # noqa: ANN001
    """روی هر Connection تازهٔ SQLite قید FK را روشن و نتیجه را تأیید می‌کند.

    اتصال‌های غیر-SQLite (psycopg/PostgreSQL) دست‌نخورده برمی‌گردند.
    """
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    _enable(dbapi_connection)
    connection_record.info[INFO_KEY] = True
    connection_record.info[BUSY_TIMEOUT_INFO_KEY] = _apply_busy_timeout(dbapi_connection)


def install() -> None:
    """سیاست را یک‌بار (idempotent) روی کلاس ``Engine`` ثبت می‌کند."""
    global _installed
    if _installed:
        return
    event.listen(Engine, "connect", _apply)
    _installed = True


def _fk_off(dbapi_connection, _record) -> None:  # noqa: ANN001
    """Listener اختصاصی Migration: FK را خاموش و مقدار را تأیید می‌کند.

    تابع در سطح ماژول ثابت است تا ``event.contains`` بتواند ثبت قبلی آن را روی
    هر Engine تشخیص دهد و از ثبت تکراری جلوگیری کند.
    """
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    try:
        dbapi_connection.execute("PRAGMA foreign_keys=OFF").close()
        state = _read_state(dbapi_connection)
        if state != 0:
            raise RuntimeError(
                "SQLite FOREIGN KEY isolation could not be disabled for "
                "migration: `PRAGMA foreign_keys=OFF` resulted in "
                f"{state!r}, expected 0. Foreign Key isolation for "
                "migration has not been established; continuing execution "
                "is not permitted."
            )
    except BaseException:  # noqa: BLE001 — اتصال نیمه‌ساخته نباید باز بماند
        try:
            dbapi_connection.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def disable_for_migration(engine: Engine) -> None:
    """FK را **فقط** برای اتصال‌های همین Engine خاموش می‌کند (مخصوص Alembic).

    بازسازی جدول در SQLite (``batch_alter_table``: ساخت جدول موقت، کپی، حذف و
    تغییر نام) با FK فعال می‌تواند در میانهٔ کپی شکست بخورد. Alembic هم همین را
    توصیه می‌کند. این تابع سیاست عمومی را دور نمی‌زند: فقط Engine موقتِ همان
    اجرای Migration را هدف می‌گیرد و هر Engine تازهٔ برنامه دوباره ``=1`` دارد.

    پس از اجرای ``PRAGMA foreign_keys=OFF`` مقدار واقعی خوانده می‌شود؛ اگر دقیقاً
    ``0`` نباشد ``RuntimeError`` بالا می‌رود و ادامهٔ کار مجاز نیست (شکست خاموش
    ممنوع). در شکست، Connection نیمه‌ساخته بسته می‌شود.

    Idempotent: فراخوانی مکرر روی یک Engine Listener تکراری ثبت نمی‌کند
    (بررسی با ``event.contains``).
    """
    if engine.dialect.name != "sqlite":
        return

    if not event.contains(engine, "connect", _fk_off):
        event.listen(engine, "connect", _fk_off)




def _connect(
    database: str | Path,
    *,
    readonly: bool,
    timeout: float,
) -> sqlite3.Connection:
    """اتصال خام SQLite با سیاست FK؛ مسیر مشترک ``connect`` و ``connect_readonly``."""
    raw = str(database)
    if raw == ":memory:":
        connection = sqlite3.connect(raw, timeout=timeout)
    else:
        path = Path(raw).resolve().as_posix()
        if readonly:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout)
        else:
            connection = sqlite3.connect(path, timeout=timeout)
    try:
        _enable(connection)
        _apply_busy_timeout(connection)
        if readonly:
            # کمربند دوم: حتی اگر کدی تلاش کند بنویسد، خودِ SQLite رد می‌کند.
            connection.execute(_QUERY_ONLY).close()
    except BaseException:  # noqa: BLE001 — اتصال نیمه‌ساخته نباید باز بماند
        connection.close()
        raise
    return connection


def connect(database: str | Path, *, timeout: float = 30.0) -> sqlite3.Connection:
    """اتصال نوشتنی مستقیم به SQLite با FK فعال و تأییدشده.

    برای هر اسکریپت/ابزاری که بیرون از SQLAlchemy کار می‌کند و **می‌نویسد**.
    اگر ``PRAGMA`` نتیجه ندهد ``RuntimeError`` بالا می‌رود و عملیات شروع نمی‌شود.
    """
    return _connect(database, readonly=False, timeout=timeout)


def connect_readonly(database: str | Path, *, timeout: float = 30.0) -> sqlite3.Connection:
    """اتصال فقط‌خواندنی (``mode=ro`` + ``query_only``) با FK فعال.

    برای گزارش/بازرسی/Backup؛ نوشتن روی چنین اتصالی از سوی SQLite رد می‌شود.
    FK اینجا برای «تغییر رفتار» روشن نمی‌شود؛ فقط وضعیت Connection معلوم و
    یکسان است و خواندن‌ها با واقعیت دیتابیس مقایسه‌پذیر می‌مانند.

    **محدودیت سخت:** ``:memory:`` پذیرفته نمی‌شود. یک پایگاه دادهٔ حافظه‌ای
    تضمین سخت Read-only ندارد (تنها ``query_only`` دارد که قابل خاموش‌کردن
    است)، بنابراین بازگرداندن آن به‌عنوان Read-only گمراه‌کننده است. در صورت
    ارسال ``:memory:`` (یا ``Path(":memory:")``) خطای ``ValueError`` بالا
    می‌رود و هیچ Connection ساخته نمی‌شود.
    """
    # Fail-closed: یک پایگاه حافظه‌ای هرگز به‌عنوان Read-only ارائه نمی‌شود.
    if str(database) == ":memory:":
        raise ValueError(
            "Read-only mode is not supported for in-memory SQLite databases: "
            "a hard read-only guarantee is not available for :memory: databases. "
            "Use an existing file-backed SQLite database instead. "
            "(Read-only mode برای SQLite حافظه‌ای تضمین سخت ندارد؛ "
            "از SQLite فایل‌محور موجود استفاده شود.)"
        )
    return _connect(database, readonly=True, timeout=timeout)


def timeout_is(connection, expected_ms: int | None = None) -> bool:  # noqa: ANN001
    """آیا ``busy_timeout`` این Connection با مقدار انتظار (یا تنظیمات) برابر است؟

    برای health/تست؛ هیچ تغییری روی Connection نمی‌دهد.
    """
    from sqlalchemy import text

    actual = int(connection.execute(text(_BUSY_READ)).scalar() or 0)
    return actual == (busy_timeout_ms() if expected_ms is None else int(expected_ms))


def is_enabled(connection) -> bool:  # noqa: ANN001
    """مقدار فعلی ``PRAGMA foreign_keys`` روی یک Connection (برای تست/health)."""
    from sqlalchemy import text

    return int(connection.execute(text("PRAGMA foreign_keys")).scalar() or 0) == 1


install()
