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
from typing import Callable, Dict, Iterable, Mapping, Optional, cast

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
        "delete_filters",
        "filters_as_delete",
        "delete_at_column",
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
        "property_ignores",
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
        delete_at_column = cfg.get("delete_at_column", "deleted_at")
        df = self._filters(
            df,
            cfg.get("filters", []),
            stream,
            mark_deleted=self._bool_value(cfg.get("filters_as_delete", False)),
            delete_at_column=delete_at_column,
        )
        df = self._delete_filters(
            df,
            cfg.get("delete_filters", []),
            stream,
            delete_at_column=delete_at_column,
        )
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
        if "deleted_at" in df.columns and "deleted_at" not in final_mapping:
            final_mapping["deleted_at"] = "deleted_at"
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

        result = self._apply_property_ignores(result, df, cfg, stream)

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
        excluded_targets = set()
        if isinstance(excluded, str):
            excluded_targets = {
                value.strip() for value in excluded.split(",") if value.strip()
            }
        elif isinstance(excluded, Iterable):
            excluded_targets = {
                str(value).strip() for value in excluded if str(value).strip()
            }

        property_ignores = cfg.get("property_ignores") or {}
        if isinstance(property_ignores, Mapping):
            for target, rule in property_ignores.items():
                if not isinstance(rule, Mapping) or "default" not in rule:
                    excluded_targets.add(str(target).strip())

        return excluded_targets

    def _apply_property_ignores(
        self,
        result: pd.DataFrame,
        source_df: pd.DataFrame,
        cfg: dict,
        stream: str,
    ) -> pd.DataFrame:
        """Apply legacy property-ignore defaults to mapped target columns.

        Config shape:
            {
              "property_ignores": {
                "articleCode": {"default": "{{PqProduct.description}}", "always": true},
                "price": {"default": 0, "always": false},
                "eanCode": {}
              }
            }

        Rules without a `default` are treated as not-sync/drop attributes by
        `_excluded_targets`. Defaults with `always=true` overwrite every row;
        otherwise they fill only null/empty mapped values.
        """
        property_ignores = cfg.get("property_ignores") or {}
        if not isinstance(property_ignores, Mapping):
            return result

        result = result.copy()
        for configured_target, rule in property_ignores.items():
            if not isinstance(rule, Mapping) or "default" not in rule:
                continue

            target = self._matching_column(result, str(configured_target))
            default_value = rule.get("default")
            always = self._bool_value(
                rule.get("always", rule.get("always_apply_default_value", False))
            )
            resolved = source_df.apply(
                lambda row: self._resolve_property_default(
                    default_value, row.to_dict()
                ),
                axis=1,
            )

            if target not in result.columns:
                result[target] = resolved
                logger.info(
                    "[TenantConfig] %s: property_ignore default created %r",
                    stream,
                    target,
                )
                continue

            if always:
                result[target] = resolved
                logger.info(
                    "[TenantConfig] %s: property_ignore default forced %r",
                    stream,
                    target,
                )
            else:
                mask = result[target].isna() | result[target].astype(str).isin(
                    ["", "nan", "None"]
                )
                if mask.any():
                    result.loc[mask, target] = resolved.loc[mask]
                    logger.info(
                        "[TenantConfig] %s: property_ignore default filled %s %r values",
                        stream,
                        int(mask.sum()),
                        target,
                    )

        return result

    def _matching_column(self, df: pd.DataFrame, configured_target: str) -> str:
        if configured_target in df.columns:
            return configured_target
        configured_lower = configured_target.lower()
        for column in df.columns:
            if str(column).lower() == configured_lower:
                return str(column)
        return configured_target

    def _bool_value(self, value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ["true", "1", "yes"]
        return bool(value)

    def _resolve_property_default(self, default_value, row: dict):
        if not isinstance(default_value, str):
            return default_value

        value = default_value.strip()
        if value == "{{!pqProduct_tags_special_case}}":
            return self._picqer_tags_special_case(row.get("tags"))

        productfields_prefix = "{{!pqProduct_productfields_special_case}}"
        if value.startswith(productfields_prefix):
            field_ids = [
                part.strip()
                for part in value[len(productfields_prefix) :].split("-")
                if part.strip()
            ]
            return self._picqer_productfields_special_case(
                row.get("productfields"),
                field_ids,
            )

        # Basic legacy template form, e.g. {{PqProduct.description}}.
        if value.startswith("{{") and value.endswith("}}"):
            path = value[2:-2].strip()
            if path.startswith("PqProduct."):
                source_column = path.split(".", 1)[1]
                return row.get(source_column)

        return default_value

    def _parse_jsonish(self, value):
        if value is None:
            return None
        if isinstance(value, float) and pd.isna(value):
            return None
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            if value == "":
                return None
            try:
                return json.loads(value)
            except Exception:
                try:
                    import ast

                    return ast.literal_eval(value)
                except Exception:
                    return None
        return None

    def _picqer_tags_special_case(self, tags_value):
        tags = self._parse_jsonish(tags_value)
        if not isinstance(tags, Mapping):
            return None
        return " - ".join(str(key) for key in tags.keys())

    def _picqer_productfields_special_case(self, productfields_value, field_ids):
        productfields = self._parse_jsonish(productfields_value)
        if not isinstance(productfields, list):
            return None
        wanted = {str(field_id) for field_id in field_ids}
        values = []
        for productfield in productfields:
            if not isinstance(productfield, Mapping):
                continue
            if str(productfield.get("idproductfield")) in wanted:
                value = productfield.get("value")
                if value is not None:
                    values.append(str(value))
        return " - ".join(values) if values else None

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
        self,
        df: pd.DataFrame,
        filters: Iterable[str],
        stream: str,
        mark_deleted: bool = False,
        delete_at_column: str = "deleted_at",
    ) -> pd.DataFrame:
        for filter_expr in filters:
            before = len(df)
            try:
                if mark_deleted:
                    keep_mask = pd.Series(df.eval(filter_expr), index=df.index)
                    keep_mask = keep_mask.fillna(False).astype(bool)
                    delete_mask = ~keep_mask
                    if bool(delete_mask.any()):
                        df.loc[delete_mask, delete_at_column] = (
                            pd.Timestamp.utcnow().isoformat()
                        )
                        logger.info(
                            "[TenantConfig] filter %r marked %s %s records deleted",
                            filter_expr,
                            int(delete_mask.sum()),
                            stream,
                        )
                    continue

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

    def _delete_filters(
        self,
        df: pd.DataFrame,
        delete_filters: Iterable[str],
        stream: str,
        delete_at_column: str = "deleted_at",
    ) -> pd.DataFrame:
        for filter_expr in delete_filters:
            try:
                delete_mask = pd.Series(df.eval(filter_expr), index=df.index)
                delete_mask = delete_mask.fillna(False).astype(bool)
                if bool(delete_mask.any()):
                    df.loc[delete_mask, delete_at_column] = (
                        pd.Timestamp.utcnow().isoformat()
                    )
                    logger.info(
                        "[TenantConfig] delete_filter %r marked %s %s records deleted",
                        filter_expr,
                        int(delete_mask.sum()),
                        stream,
                    )
            except Exception as e:
                logger.warning(
                    "[TenantConfig] delete_filter %r failed: %s. Skipping.",
                    filter_expr,
                    e,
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
            row_filter_fn = cast(Callable[[dict], object], row_filter_fn)
            mask = pd.Series(
                df.apply(lambda row, fn=row_filter_fn: bool(fn(row.to_dict())), axis=1),
                index=df.index,
            ).astype(bool)
            df = df.loc[mask].copy()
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
                row_transform_fn = cast(Callable[[dict], object], row_transform_fn)
                df[col] = df.apply(
                    lambda row, fn=row_transform_fn: fn(row.to_dict()), axis=1
                )
            except Exception as e:
                logger.warning("[TenantConfig] row_transform %r failed: %s", col, e)
        return df

    # ── Tier 3 ──────────────────────────────────────────────────────────────

    def _get_hook_fn(self, name: str | None) -> Callable | None:
        if not self._hooks or not name:
            return None
        fn = getattr(self._hooks, name, None)
        if fn is None:
            logger.warning("[TenantConfig] Hook %r not found in custom_hooks.py", name)
        return fn

    def _hook_filter(
        self, df: pd.DataFrame, fn_name: str | None, stream: str
    ) -> pd.DataFrame:
        hook_fn = self._get_hook_fn(fn_name)
        if hook_fn is None:
            return df
        before = len(df)
        hook_fn = cast(Callable[[dict], object], hook_fn)
        mask = pd.Series(
            df.apply(lambda row: bool(hook_fn(row.to_dict())), axis=1),
            index=df.index,
        ).astype(bool)
        df = df.loc[mask].copy()
        removed = before - len(df)
        if removed:
            logger.info("[TenantConfig] hook %r: -%s %s", fn_name, removed, stream)
        return df

    def _hook_transform(self, df: pd.DataFrame, fn_name: str | None) -> pd.DataFrame:
        hook_fn = self._get_hook_fn(fn_name)
        if hook_fn is None:
            return df
        try:
            hook_fn = cast(Callable[[dict], object], hook_fn)
            df = pd.DataFrame(
                df.apply(lambda row: pd.Series(hook_fn(row.to_dict())), axis=1)
            )
        except Exception as e:
            logger.warning("[TenantConfig] hook transform %r failed: %s", fn_name, e)
        return df
