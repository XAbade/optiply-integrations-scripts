"""
Export Framework - Core base that rarely needs changes
======================================================
This module provides the stable foundation. Add new exports here
without touching the core framework.
"""

import os
import json
import pandas as pd
import gluestick as gs
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List, Callable
from datetime import datetime, timezone


class ExportFramework:
    """
    Main framework orchestrator. Handles the boilerplate:
    - Snapshot management
    - API pagination
    - Singer output
    - Resend logic
    """

    def __init__(self, config, auth, snapshot_dir: str, output_dir: str):
        self.config = config
        self.auth = auth
        self.SNAPSHOT_DIR = snapshot_dir
        self.OUTPUT_DIR = output_dir
        self.optiply_base_url = config.optiply_base_url

    # === Snapshot Operations ===
    def get_snapshot(self, stream: str, converters: dict = None) -> Optional[pd.DataFrame]:
        path = f"{self.SNAPSHOT_DIR}/{stream}.snapshot.csv"
        if os.path.isfile(path):
            return pd.read_csv(path, converters=converters or {})
        return None

    def snapshot_records(self, stream_data: pd.DataFrame, stream: str, pk: str = "id") -> Optional[pd.DataFrame]:
        if stream_data is None or stream_data.empty:
            return None
        path = f"{self.SNAPSHOT_DIR}/{stream}.snapshot.csv"

        if os.path.isfile(path):
            snapshot = pd.read_csv(path, dtype="object")
            snapshot[pk] = snapshot[pk].astype(str)
        else:
            snapshot = None

        if snapshot is not None:
            stream_data[pk] = stream_data[pk].astype(str)
            stream_data = pd.concat([snapshot, stream_data])
            stream_data = stream_data.drop_duplicates(pk, keep="last")
            stream_data.to_csv(path, index=False)
            return stream_data.drop_duplicates(pk, keep=False)
        else:
            stream_data.to_csv(path, index=False)
            return stream_data

    # === API Operations ===
    def fetch_new(self, url: str, snapshot_name: str, id_field: str = "id") -> Optional[pd.DataFrame]:
        """Fetch new records since last snapshot."""
        snap = self.get_snapshot(snapshot_name)
        if snap is not None and not snap.empty:
            last_check = pd.to_datetime(snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ") if "updated_at" in snap.columns else \
                         pd.to_datetime(snap["created_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url = f"{url}&filter[updatedAt][gt]={last_check}" if "updatedAt" in url else url

        data = self.auth.get_data(url)
        df = pd.DataFrame(data)
        return df if df is not None and not df.empty else None

    def fetch_by_ids(self, url_template: str, id_list: str, id_field: str = "id") -> Optional[pd.DataFrame]:
        """Fetch specific records by ID (for resend)."""
        if not id_list:
            return None
        url = url_template.format(id_list)
        data = self.auth.get_data(url)
        df = pd.DataFrame(data)
        return df if df is not None and not df.empty else None

    # === Output Operations ===
    def to_singer(self, df: pd.DataFrame, stream_name: str):
        """Write DataFrame to singer format."""
        if df is not None and not df.empty:
            gs.to_singer(df, stream_name, self.OUTPUT_DIR)

    def to_csv(self, df: pd.DataFrame, filename: str):
        """Write DataFrame to CSV."""
        if df is not None and not df.empty:
            df.to_csv(f"{self.OUTPUT_DIR}/{filename}", index=False)


# ============================================================================
# HOOKS SYSTEM - Easy to customize without touching core
# ============================================================================

class ExportHooks:
    """
    Extension points for custom logic. Override any method in your subclass.
    """

    def preprocess_raw(self, df: pd.DataFrame) -> pd.DataFrame:
        """Called after exploding JSON attributes. Return modified df."""
        return df

    def select_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Select and rename columns. Return modified df."""
        return df

    def filter_records(self, df: pd.DataFrame) -> pd.DataFrame:
        """Filter records (e.g., by remoteId). Return modified df."""
        return df

    def enrich_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Enrich with additional data (e.g., merge suppliers, products)."""
        return df

    def transform_records(self, df: pd.DataFrame) -> pd.DataFrame:
        """Final transformation before output."""
        return df

    def format_output(self, df: pd.DataFrame) -> pd.DataFrame:
        """Target-specific formatting."""
        return df


# ============================================================================
# STANDARD EXPORTER - Most common case, minimal overrides needed
# ============================================================================

class StandardExporter:
    """
    Standard exporter with hooks for customization.
    Most exports can use this with just a few hook overrides.
    """

    def __init__(self, framework: ExportFramework, hooks: ExportHooks = None):
        self.fw = framework
        self.hooks = hooks or ExportHooks()

    @property
    @abstractmethod
    def snapshot_name(self) -> str:
        """Snapshot name (e.g., 'export_optiply_products')."""
        pass

    @property
    @abstractmethod
    def stream_name(self) -> str:
        """Output stream name (e.g., 'Products')."""
        pass

    @property
    def api_endpoint(self) -> str:
        """API endpoint path (e.g., '/products')."""
        return f"{self.fw.optiply_base_url}{self.endpoint_path}"

    @property
    @abstractmethod
    def endpoint_path(self) -> str:
        """API endpoint (e.g., '/products')."""
        pass

    @property
    def attributes_column(self) -> str:
        """JSON column to explode (default: 'attributes')."""
        return "attributes"

    def get_base_url(self) -> str:
        """Base URL for fetching records. Override for custom filtering."""
        return f"{self.api_endpoint}?page[limit]=100"

    def get_resend_url(self) -> str:
        """URL template for resend. Override if non-standard."""
        return f"{self.api_endpoint}?filter[id]=[{{}}]"

    def run(self) -> bool:
        """Main execution flow."""
        # 1. Check if enabled
        if not self.is_enabled():
            print(f"Skipping {self.snapshot_name}, not enabled")
            return False

        print(f"Processing {self.snapshot_name}...")

        # 2. Fetch new records
        df = self._fetch_records()
        if df is None or df.empty:
            print(f"No new {self.snapshot_name}")
            return False

        # 3. Process records
        df = self._process_records(df)

        # 4. Output
        if df is not None and not df.empty:
            self._output(df)

        return True

    def is_enabled(self) -> bool:
        """Check if this exporter is enabled. Override in subclass."""
        return True

    def _fetch_records(self) -> Optional[pd.DataFrame]:
        """Fetch records from API."""
        # Get new records
        new_df = self.fw.fetch_new(self.get_base_url(), self.snapshot_name)

        # Get resend records
        resend_ids = self._get_resend_ids()
        if resend_ids:
            resend_df = self.fw.fetch_by_ids(self.get_resend_url(), resend_ids)
            if resend_df is not None:
                if new_df is None:
                    new_df = resend_df
                else:
                    new_df = pd.concat([new_df, resend_df])

        return new_df

    def _get_resend_ids(self) -> Optional[str]:
        """Get resend IDs from config. Override in subclass."""
        return None

    def _process_records(self, df: pd.DataFrame) -> Optional[pd.DataFrame]:
        """Process records through hooks."""
        if df is None or df.empty:
            return None

        # Explode attributes
        if self.attributes_column in df.columns:
            df = gs.explode_json_to_cols(df, self.attributes_column)

        # Apply hooks
        df = self.hooks.preprocess_raw(df)
        df = self.hooks.select_columns(df)
        df = self.hooks.filter_records(df)
        df = self.hooks.enrich_data(df)
        df = self.hooks.transform_records(df)
        df = self.hooks.format_output(df)

        return df

    def _output(self, df: pd.DataFrame):
        """Write output to singer."""
        self.fw.to_singer(df, self.stream_name)

    def _save_snapshot(self, df: pd.DataFrame, pk: str = "id"):
        """Save to snapshot."""
        self.fw.snapshot_records(df, self.snapshot_name, pk=pk)
