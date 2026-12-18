"""Read / upsert analysis CSV rows."""

from __future__ import annotations

import csv
from pathlib import Path

from footbol.constants import CSV_HEADER
from footbol.models import AnalysisRow


def _row_key(row: AnalysisRow) -> str:
    return f"{row.home}\x1f{row.away}\x1f{row.comp}"


def _analysis_from_fields(fields: list[str]) -> AnalysisRow:
    return AnalysisRow(
        home=fields[0],
        away=fields[1],
        comp=fields[2],
        goal_percent=float(fields[3]),
        win_percent=float(fields[4]),
        table_diff=float(fields[5]),
        home_form=float(fields[6]),
        away_loss_form=float(fields[7]),
        home_gen_form=float(fields[8]),
        h2h_home_name=fields[9],
        h2h_form=float(fields[10]),
        home_gf=int(fields[11]),
        away_ga=int(fields[12]),
        home_ga=int(fields[13]),
        away_gf=int(fields[14]),
        h2h_goals=int(fields[15]),
    )


def _row_to_list(row: AnalysisRow) -> list:
    return [
        row.home,
        row.away,
        row.comp,
        row.goal_percent,
        row.win_percent,
        row.table_diff,
        row.home_form,
        row.away_loss_form,
        row.home_gen_form,
        row.h2h_home_name,
        row.h2h_form,
        row.home_gf,
        row.away_ga,
        row.home_ga,
        row.away_gf,
        row.h2h_goals,
    ]


def upsert_analysis_row(csv_path: str, row: AnalysisRow) -> None:
    path = Path(csv_path)
    lines: list[list] = []
    if path.exists() and path.stat().st_size > 0:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            lines = list(reader)
    else:
        lines = [CSV_HEADER.split(",")]

    key = _row_key(row)
    replaced = False
    for i in range(1, len(lines)):
        if len(lines[i]) < 3:
            continue
        existing = AnalysisRow(home=lines[i][0], away=lines[i][1], comp=lines[i][2])
        if _row_key(existing) == key:
            lines[i] = _row_to_list(row)
            replaced = True
            break

    if not replaced:
        lines.append(_row_to_list(row))

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerows(lines)
