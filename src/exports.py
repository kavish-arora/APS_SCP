import io
import pandas as pd


def to_csv_bytes(df): return df.to_csv(index=False).encode("utf-8")


def to_excel_bytes(sheets):
    """sheets: {name: DataFrame}. Timezone-naive datetimes only."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name[:31], index=False)
    return buf.getvalue()
