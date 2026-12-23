"""One-off repair: imperial users whose height was saved as inches in users.height_cm.

Before the HeightInput fix, onboarding labelled height "in" for imperial users and saved
the raw number into height_cm (e.g. 70 in stored as 70 cm). Any imperial row under
100 cm is treated as inches and converted (×2.54).

Run:
    PYTHONPATH=app python -m scripts.fix_imperial_heights           # dry run (default)
    PYTHONPATH=app python -m scripts.fix_imperial_heights --apply   # write changes
"""

import argparse
from pathlib import Path

from dotenv import load_dotenv

from db.connection import get_connection

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

_THRESHOLD_CM = 100  # below this, a stored "cm" value can only be inches
_SELECT = """
    SELECT id, units, height_cm, ROUND((height_cm * 2.54)::numeric, 1) AS corrected_cm
    FROM users
    WHERE units = 'imperial' AND height_cm < %s
    ORDER BY id
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the corrections (default: dry run)")
    args = parser.parse_args()

    with get_connection() as conn:
        rows = conn.execute(_SELECT, (_THRESHOLD_CM,)).fetchall()
        if not rows:
            print("No imperial users with height_cm under 100. Nothing to fix.")
            return

        print(f"{'user_id':>8}  {'units':<9} {'height_cm':>9}  →  corrected_cm")
        for r in rows:
            print(f"{r['id']:>8}  {r['units']:<9} {float(r['height_cm']):>9g}  →  {float(r['corrected_cm']):g}")

        if not args.apply:
            print(f"\nDry run: {len(rows)} row(s) would change. Re-run with --apply to write.")
            return

        ids = [r["id"] for r in rows]
        updated = conn.execute(
            """
            UPDATE users
            SET height_cm = ROUND((height_cm * 2.54)::numeric, 1), updated_at = NOW()
            WHERE id = ANY(%s) AND units = 'imperial' AND height_cm < %s
            """,
            (ids, _THRESHOLD_CM),
        ).rowcount
        conn.commit()
        print(f"\nUpdated {updated} row(s).")


if __name__ == "__main__":
    main()
