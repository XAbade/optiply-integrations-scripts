"""
Tenant ETL Config Framework.

This module is intentionally small and dependency-light so it can later be
extracted into a shared ETL dependency.  It supports the Optiply ETL mapping
convention used by `apply_final_mapping`:

    {target_column: source_column}

Tenant custom mappings override or extend a base mapping.  Example config:

    {
      "custom_mappings": {
        "products": {
          "mapping": {
            "name": "description",
            "new_column": "source_column"
          },
          "filters": ["active == True"],
          "not_sync_attributes": ["price", "eanCode"]
        }
      }
    }

Shorthand is also supported for backwards compatibility:

    "products": {
      "name": "description",
      "new_column": "source_column"
    }
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
from pathlib import Path
from types import ModuleType
from typing import Callable, Dict, Iterable, Mapping, Optional

import pandas as pd  # type: ignore[import-not-found]

logger = logging.getLogger(__name__)


class TenantConfig:
    """Tenant-specific config, mapping, filtering, transforms, and hooks."""

    # Keys that are not shorthand mapping entries.
    _RESERVED_CFG_KEYS = {
        "mapping",
        "column_map",  # alias for mapping, using target -> source convention
        "computed",
        "filters",
        "transforms",
        "row_filters",
        "row_transforms",
        "hooks",
        "source_column_map",  # optional source -> target rename before mapping
        "rename",  # alias for source_column_map
        "exclude",
        "drop",
        "ignore_attributes",
        "not_sync_attributes",
    }

    _SAFE_BUILTINS = {
        "round": round,
        "len": len,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "list": list,
        "dict": dict,
        "abs": abs,
        "min": min,
        "max": max,
    }

    def __init__(self, config: Optional[dict] = None, hooks=None):
        self._config = config or {}
        self._hooks = hooks

    @classmethod
    def load(
        cls,
        config_path: str = "./config.json",
        hooks_path: str = "custom_hooks.py",
    ) -> "TenantConfig":
        """Load tenant config and optional hook module."""
        config = {}
        try:
            if os.path.exists(config_path):
                with open(config_path) as f:
                    config = json.load(f)
                logger.info(
                    "[TenantConfig] Loaded config for: %s",
                    list(config.get("custom_mappings", {}).keys()),
                )
            else:
                logger.info("[TenantConfig] No config found at %s", config_path)
        except Exception as e:
            logger.warning(
                "[TenantConfig] Could not load config: %s. Using defaults.", e
            )
            config = {}

        hooks = cls._load_hooks(hooks_path)
        if hooks:
            logger.info("[TenantConfig] Loaded hook file: %s", hooks_path)

        return cls(config, hooks)

    @staticmethod
    def _load_hooks(path: str) -> Optional[ModuleType]:
        p = Path(path)
        if not p.exists():
            return None
        try:
            spec = importlib.util.spec_from_file_location("custom_hooks", p)
            if spec is None or spec.loader is None:
                logger.warning(
                    "[TenantConfig] Could not load %s: invalid module spec", path
                )
                return None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception as e:
            logger.warning("[TenantConfig] Could not load %s: %s", path, e)
            return None

    def stream_config(self, stream: str) -> dict:
        """Return custom mapping config for a target entity/stream.

        Exact keys win.  For backwards compatibility, `products/items` can be
        matched by `products` if no exact key exists.
        """
        custom_mappings = self._config.get("custom_mappings", {}) or {}
        if stream in custom_mappings:
            cfg = custom_mappings.get(stream) or {}
            return cfg if isinstance(cfg, dict) else {}

        # Backwards-compatible aliases such as "products/items".
        prefixed_key = next(
            (key for key in custom_mappings if key.startswith(f"{stream}/")), None
        )
        if prefixed_key:
            cfg = custom_mappings.get(prefixed_key) or {}
            return cfg if isinstance(cfg, dict) else {}

        return {}

    def apply(self, df: Optional[pd.DataFrame], stream: str) -> Optional[pd.DataFrame]:
        """Apply configured raw-data filters/transforms/hooks without mapping.

        Use this when you only need tenant-specific filtering/transforms.  Use
        `map()` when you want `apply_final_mapping`-style output mapping.
        """
        if df is None:
            return None
        if df.empty:
            return df

        cfg = self.stream_config(stream)
        original_len = len(df)
        df = df.copy()

        df = self._rename_columns(
            df, cfg.get("source_column_map") or cfg.get("rename") or {}
        )
        df = self._computed(df, cfg.get("computed", {}))
        df = self._filters(df, cfg.get("filters", []), stream)
        df = self._transforms(df, cfg.get("transforms", {}))
        df = self._row_filters(df, cfg.get("row_filters", []), stream)
        df = self._row_transforms(df, cfg.get("row_transforms", {}))

        hooks_cfg = cfg.get("hooks", {}) or {}
        df = self._hook_filter(df, hooks_cfg.get("filter"), stream)
        df = self._hook_transform(df, hooks_cfg.get("transform"))
        if df is None:
            return None

        if len(df) != original_len:
            logger.info(
                "[TenantConfig] %s: %s → %s records after config",
                stream,
                original_len,
                len(df),
            )

        return df.reset_index(drop=True)

    def map(
        self,
        df: Optional[pd.DataFrame],
        stream: str,
        base_mapping: Mapping[str, str],
        required: Optional[Iterable[str]] = None,
        missing_value=None,
    ) -> Optional[pd.DataFrame]:
        """Map source data into target columns using base + tenant mappings.

        Mapping convention is target column -> source column. Tenant mappings
        override base mapping keys and may add new target columns not present in
        the base mapping; new entries are appended in config order.
        """
        if df is None or df.empty:
            return None

        cfg = self.stream_config(stream)
        df = self.apply(df, stream)
        if df is None or df.empty:
            return None

        final_mapping = self.final_mapping(base_mapping, cfg)
        required = set(required or [])
        missing_required = [
            target
            for target in required
            if target not in final_mapping or final_mapping[target] not in df.columns
        ]
        if missing_required:
            raise ValueError(
                f"[TenantConfig] {stream}: missing required mapped columns: "
                f"{missing_required}. Available source columns: {list(df.columns)}"
            )

        result = pd.DataFrame(index=df.index)
        for target_col, source_col in final_mapping.items():
            if source_col in df.columns:
                result[target_col] = df[source_col]
            else:
                logger.warning(
                    "[TenantConfig] %s: source column %r for target %r is missing; "
                    "filling with %r",
                    stream,
                    source_col,
                    target_col,
                    missing_value,
                )
                result[target_col] = missing_value

        excluded_targets = self._excluded_targets(cfg)
        excluded_required = sorted(required.intersection(excluded_targets))
        if excluded_required:
            raise ValueError(
                f"[TenantConfig] {stream}: required columns cannot be excluded: "
                f"{excluded_required}"
            )
        if excluded_targets:
            result = result.drop(columns=list(excluded_targets), errors="ignore")

        return result.reset_index(drop=True) if not result.empty else None

    def final_mapping(
        self, base_mapping: Mapping[str, str], cfg: Optional[dict] = None
    ) -> Dict[str, str]:
        """Return base mapping with tenant overrides/extensions applied."""
        final = dict(base_mapping or {})
        for target_col, source_col in self._mapping_overrides(cfg or {}).items():
            final[target_col] = source_col
        return final

    def _mapping_overrides(self, cfg: dict) -> Dict[str, str]:
        """Extract target -> source mapping from advanced or shorthand config."""
        mapping: Dict[str, str] = {}

        advanced = cfg.get("mapping") or cfg.get("column_map") or {}
        if isinstance(advanced, dict):
            mapping.update({k: v for k, v in advanced.items() if v is not None})

        shorthand = {
            k: v
            for k, v in cfg.items()
            if k not in self._RESERVED_CFG_KEYS and isinstance(v, str)
        }
        mapping.update(shorthand)
        return mapping

    def _excluded_targets(self, cfg: dict) -> set[str]:
        """Extract target columns to omit from final mapped output."""
        excluded = (
            cfg.get("not_sync_attributes")
            or cfg.get("ignore_attributes")
            or cfg.get("exclude")
            or cfg.get("drop")
            or []
        )
        if isinstance(excluded, str):
            return {value.strip() for value in excluded.split(",") if value.strip()}
        if isinstance(excluded, Iterable):
            return {str(value).strip() for value in excluded if str(value).strip()}
        return set()

    # ── Tier 1 ──────────────────────────────────────────────────────────────

    def _rename_columns(
        self, df: pd.DataFrame, mapping: Mapping[str, str]
    ) -> pd.DataFrame:
        """Rename source columns before mapping. Convention: source -> target."""
        if not mapping:
            return df
        rename = {
            source: target for source, target in mapping.items() if source in df.columns
        }
        if rename:
            logger.info("[TenantConfig] source_column_map: %s", rename)
        return df.rename(columns=rename)

    def _computed(self, df: pd.DataFrame, computed: Mapping[str, str]) -> pd.DataFrame:
        for col, expr in computed.items():
            try:
                df[col] = df.eval(expr)
                logger.info("[TenantConfig] computed %r = %r", col, expr)
            except Exception as e:
                logger.warning(
                    "[TenantConfig] computed %r failed (%r): %s", col, expr, e
                )
        return df

    def _filters(
        self, df: pd.DataFrame, filters: Iterable[str], stream: str
    ) -> pd.DataFrame:
        for filter_expr in filters:
            before = len(df)
            try:
                df = df.query(filter_expr)
                removed = before - len(df)
                if removed:
                    logger.info(
                        "[TenantConfig] filter %r: -%s %s", filter_expr, removed, stream
                    )
            except Exception as e:
                logger.warning(
                    "[TenantConfig] filter %r failed: %s. Skipping.", filter_expr, e
                )
        return df

    def _transforms(
        self, df: pd.DataFrame, transforms: Mapping[str, str]
    ) -> pd.DataFrame:
        for col, expr in transforms.items():
            try:
                df[col] = df.eval(expr)
                logger.info("[TenantConfig] transform %r = %r", col, expr)
            except Exception as e:
                logger.warning(
                    "[TenantConfig] transform %r failed (%r): %s", col, expr, e
                )
        return df

    # ── Tier 2 ──────────────────────────────────────────────────────────────

    def _parse_lambda(self, expr: str) -> Optional[Callable]:
        try:
            fn = eval(expr, {"__builtins__": self._SAFE_BUILTINS})
            if callable(fn):
                return fn
        except Exception as e:
            logger.warning("[TenantConfig] Could not parse lambda %r: %s", expr, e)
        return None

    def _row_filters(
        self, df: pd.DataFrame, row_filters: Iterable[str], stream: str
    ) -> pd.DataFrame:
        for expr in row_filters:
            row_filter_fn = self._parse_lambda(expr)
            if row_filter_fn is None:
                continue
            before = len(df)
            mask = df.apply(lambda row: bool(row_filter_fn(row.to_dict())), axis=1)
            df = df[mask]
            removed = before - len(df)
            if removed:
                logger.info(
                    "[TenantConfig] row_filter removed %s %s records", removed, stream
                )
        return df

    def _row_transforms(
        self, df: pd.DataFrame, row_transforms: Mapping[str, str]
    ) -> pd.DataFrame:
        for col, expr in row_transforms.items():
            row_transform_fn = self._parse_lambda(expr)
            if row_transform_fn is None:
                continue
            try:
                df[col] = df.apply(lambda row: row_transform_fn(row.to_dict()), axis=1)
            except Exception as e:
                logger.warning("[TenantConfig] row_transform %r failed: %s", col, e)
        return df

    # ── Tier 3 ──────────────────────────────────────────────────────────────

    def _get_hook_fn(self, name: Optional[str]) -> Optional[Callable]:
        if not self._hooks or not name:
            return None
        fn = getattr(self._hooks, name, None)
        if fn is None:
            logger.warning("[TenantConfig] Hook %r not found in custom_hooks.py", name)
        return fn

    def _hook_filter(
        self, df: pd.DataFrame, fn_name: Optional[str], stream: str
    ) -> pd.DataFrame:
        hook_fn = self._get_hook_fn(fn_name)
        if hook_fn is None:
            return df
        before = len(df)
        mask = df.apply(lambda row: bool(hook_fn(row.to_dict())), axis=1)
        df = df[mask]
        removed = before - len(df)
        if removed:
            logger.info("[TenantConfig] hook %r: -%s %s", fn_name, removed, stream)
        return df

    def _hook_transform(self, df: pd.DataFrame, fn_name: Optional[str]) -> pd.DataFrame:
        hook_fn = self._get_hook_fn(fn_name)
        if hook_fn is None:
            return df
        try:
            df = df.apply(lambda row: pd.Series(hook_fn(row.to_dict())), axis=1)
        except Exception as e:
            logger.warning("[TenantConfig] hook transform %r failed: %s", fn_name, e)
        return df
