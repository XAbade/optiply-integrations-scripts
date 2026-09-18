"""Run with: ../../.venv/bin/python utils/test_snapshot_ids.py"""
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from tools import get_snapshot


def test_snapshot_ids():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "sample.snapshot.csv"
        original = (
            "remoteId,buyOrderId,productId,optiply_id,InputId,quantity,name\n"
            "123.0,456.0,789,111.0,222.0,1.5,item.0\n"
            "pos_123.0,,790,,223.0,2.0,other\n"
            "456.00,457.0,791,112.0,224.0,3.0,last\n"
        )
        path.write_text(original)
        snapshot = get_snapshot("sample", directory)
        assert snapshot is not None
        assert snapshot["remoteId"].tolist() == ["123", "pos_123.0", "456"]
        for column in ["buyOrderId", "productId", "optiply_id", "InputId"]:
            assert not snapshot[column].dropna().astype(str).str.endswith(".0").any()
        assert pd.isna(snapshot.loc[1, "buyOrderId"])
        assert pd.isna(snapshot.loc[1, "optiply_id"])
        assert snapshot["quantity"].tolist() == [1.5, 2.0, 3.0]
        assert snapshot.loc[0, "name"] == "item.0"
        # Existing consumers use both numeric joins and string membership checks.
        assert len(pd.DataFrame({"buyOrderId": [456, 457]}).merge(snapshot)) == 2
        assert snapshot["remoteId"].isin(["123", "456"]).sum() == 2
        merged = pd.DataFrame({"remoteId": ["123", "missing"]}).merge(snapshot, how="left")
        assert merged.loc[0, "productId"] == 789
        assert str(merged.loc[0, "productId"]) == "789"
        assert pd.isna(merged.loc[1, "productId"])
        assert path.read_text() == original
        assert get_snapshot("missing", directory) is None
        path.write_text("remoteId,quantity\n")
        empty = get_snapshot("sample", directory)
        assert empty is not None and empty.empty
        path.write_text("remoteId,quantity\n1.5,2.0\n")
        fractional = get_snapshot("sample", directory)
        assert fractional is not None and fractional.loc[0, "remoteId"] == 1.5


if __name__ == "__main__":
    test_snapshot_ids()
    print("PASS: snapshot ID cleanup, joins, nulls, unchanged values/files")
