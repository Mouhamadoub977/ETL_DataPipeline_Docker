"""Run against an empty, disposable PostgreSQL database."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from loader_script import connect


def snapshot(connection):
    with connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM retail_demo")
        raw_count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT invoiceno, description, customerid, total "
            "FROM retail_demo_transformed ORDER BY invoiceno"
        )
        cleaned = cursor.fetchall()
        return raw_count, cleaned


def main():
    connection = connect()
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('retail_demo'), to_regclass('retail_demo_transformed')")
            if cursor.fetchone() != (None, None):
                raise SystemExit("Le test exige une base PostgreSQL de démo vide.")
        expected = (4, [(100, "Lampe", 12001, 10.0), (101, "Unknown", 0, 4.5)])
        for run in (1, 2):
            subprocess.run([sys.executable, str(ROOT / "src" / "loader_script.py")], check=True)
            observed = snapshot(connection)
            if observed != expected:
                raise AssertionError(f"Passage {run}: attendu {expected!r}, obtenu {observed!r}")
            print(f"Passage {run} : 4 lignes brutes, 2 transformées, total 14,50.", flush=True)
        print("OK : la relance du même CSV n’a ajouté aucune ligne.", flush=True)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
