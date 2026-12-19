import hashlib
import io
import os
import re
import time
from pathlib import Path

import pandas as pd
import psycopg2
from dotenv import load_dotenv
from psycopg2 import sql
from psycopg2.extras import execute_values


def connect():
    params = {
        "host": os.getenv("DWH_HOST"),
        "port": os.getenv("DWH_PORT"),
        "dbname": os.getenv("DWH_DB"),
        "user": os.getenv("DWH_USER"),
        "password": os.getenv("DWH_PASSWORD"),
        "connect_timeout": 5,
    }
    for attempt in range(5):
        try:
            return psycopg2.connect(**params)
        except psycopg2.OperationalError:
            if attempt == 4:
                raise
            time.sleep(2)


def column_type(column):
    if pd.api.types.is_bool_dtype(column):
        return "BOOLEAN"
    if pd.api.types.is_integer_dtype(column):
        return "BIGINT"
    if pd.api.types.is_float_dtype(column):
        return "DOUBLE PRECISION"
    return "TEXT"


def insert_frame(cursor, table, frame):
    names = [name.lower() for name in frame.columns]
    if len(set(names)) != len(names) or any(
        not name or len(name.encode("utf-8")) > 63 for name in names
    ):
        raise ValueError(f"Noms de colonnes ambigus ou trop longs : {table}")

    cursor.execute(
        sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(
                sql.SQL("{} {}").format(sql.Identifier(name), sql.SQL(column_type(frame[original])))
                for name, original in zip(names, frame.columns)
            ),
        )
    )
    rows = frame.astype(object).where(pd.notna(frame), None)
    execute_values(
        cursor,
        sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
            sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, names))
        ),
        rows.itertuples(index=False, name=None),
        page_size=1000,
    )


def transform(raw):
    required = {"CustomerID", "Description", "InvoiceDate", "Quantity", "UnitPrice"}
    missing = required.difference(raw.columns)
    if missing:
        raise ValueError(f"Colonnes manquantes : {', '.join(sorted(missing))}")
    frame = raw.copy()
    frame["CustomerID"] = frame["CustomerID"].fillna(0)
    frame["Description"] = frame["Description"].fillna("Unknown")
    frame["InvoiceDate"] = pd.to_datetime(frame["InvoiceDate"], errors="coerce").dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    frame["Quantity"] = pd.to_numeric(frame["Quantity"], errors="coerce")
    frame["UnitPrice"] = pd.to_numeric(frame["UnitPrice"], errors="coerce")
    frame["Total"] = frame["Quantity"] * frame["UnitPrice"]
    return frame.loc[frame["UnitPrice"] > 0]


def has_rows(cursor, table):
    cursor.execute("SELECT to_regclass(%s)", (table,))
    if cursor.fetchone()[0] is None:
        return False
    cursor.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(table)))
    return cursor.fetchone()[0]


def load_csv(connection, path):
    table = path.stem.lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,50}", table) or table.endswith("_transformed"):
        raise ValueError(f"Nom de fichier CSV non pris en charge : {path.name}")
    target = f"{table}_transformed"
    payload = path.read_bytes()
    fingerprint = hashlib.sha256(payload).hexdigest()

    # Le registre et les deux tables sont écrits dans la même transaction.
    with connection, connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO _etl_loaded_files (source_name, content_sha256)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            RETURNING 1
            """,
            (table, fingerprint),
        )
        if cursor.fetchone() is None:
            print(f"{path.name} ignoré : contenu déjà chargé.")
            return

        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM _etl_loaded_files "
            "WHERE source_name = %s AND content_sha256 <> %s)",
            (table, fingerprint),
        )
        known_source = cursor.fetchone()[0]
        if not known_source and (has_rows(cursor, table) or has_rows(cursor, target)):
            raise ValueError(
                f"Tables déjà alimentées hors registre pour {path.name}. "
                "Utiliser une base de démo neuve ou préparer une reprise des données."
            )

        raw = pd.read_csv(io.BytesIO(payload))
        cleaned = transform(raw)
        insert_frame(cursor, table, raw)
        insert_frame(cursor, target, cleaned)
    print(f"{path.name} : {len(raw)} lignes brutes, {len(cleaned)} transformées.")


def main():
    load_dotenv()
    data_dir = Path(os.getenv("ETL_DATA_PATH", "/opt/Projet_Mouha/data"))
    files = sorted(data_dir.glob("*.csv"))
    if not files:
        raise SystemExit(f"Aucun CSV trouvé dans {data_dir}")
    if len({path.stem.lower() for path in files}) != len(files):
        raise SystemExit("Deux noms de fichiers correspondent à la même table.")

    connection = connect()
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS _etl_loaded_files (
                    source_name TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    PRIMARY KEY (source_name, content_sha256)
                )
                """
            )
        for path in files:
            load_csv(connection, path)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
