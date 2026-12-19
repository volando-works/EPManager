from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DB_PATH

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate(eng) -> None:
    """Simple migrations for existing databases: adds new columns that are not there yet."""
    added = {
        "categories": {"parent_id": "INTEGER REFERENCES categories(id)"},
        "parts": {"condition": "VARCHAR(8) NOT NULL DEFAULT ''", "country": "VARCHAR(64) NOT NULL DEFAULT ''",
                  "kicad_symbol": "VARCHAR(200) NOT NULL DEFAULT ''",
                  "kicad_footprint": "VARCHAR(200) NOT NULL DEFAULT ''",
                  "former_location": "VARCHAR(300) NOT NULL DEFAULT ''"},
        "locations": {"photo": "VARCHAR(200) NOT NULL DEFAULT ''", "sort": "INTEGER NOT NULL DEFAULT 0"},
        "stock_movements": {"kind": "VARCHAR(16) NOT NULL DEFAULT ''"},
    }
    with eng.begin() as conn:
        for table, cols in added.items():
            have = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for col, ddl in cols.items():
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
                    if (table, col) == ("stock_movements", "kind"):
                        # earlier, a take for boards without a comment was written as the word "Production" in the
                        # site's language: those become production takes (the badge says it now) without the word
                        conn.exec_driver_sql("UPDATE stock_movements SET kind = 'production', note = '' "
                                             "WHERE delta < 0 AND note IN ('Production', 'Виробництво', 'Producción')")
