# Export ETL Framework

Export ETL for pushing data from Optiply to external systems (Shopify, Exact, WooCommerce, etc.)

## Architecture

```
utils/
├── framework.py   # Core - rarely needs changes
├── exports.py    # Standard exports + registry
├── exporters.py  # Complex/custom exporters
├── config.py     # Configuration management
├── auth.py       # Optiply authentication
└── tools.py      # Utilities
```

- **framework.py** - Handles boilerplate: snapshots, API pagination, singer output
- **exports.py** - Standard export implementations with hooks system
- **exporters.py** - Complex exports needing custom logic (receipts, production, transfers)

## Quick Start

```python
from utils.config import ConfigManager
from utils.auth import OptiplyAuthenticator
from utils.framework import ExportFramework
from utils.exports import run_all_exporters

# Initialize
config = ConfigManager(snapshot_dir, root_dir)
auth = OptiplyAuthenticator(config.api_creds, config_path)
fw = ExportFramework(config, auth, snapshot_dir, output_dir)

# Run all exporters
results = run_all_exporters(fw)
```

---

## How to Add a New Export

### Simple Export (Recommended)

For most exports, use the hooks system in `exports.py`:

```python
# In utils/exports.py

class MyExportHooks(ExportHooks):
    """Override only the methods you need."""

    def select_columns(self, df):
        """Select and rename columns."""
        cols = [c for c in df.columns if c in ["id", "attributes.name", "attributes.code"]]
        return df[cols].rename(columns={
            "attributes.name": "name",
            "attributes.code": "code"
        })

    def enrich_data(self, df):
        """Merge with other data (optional)."""
        # Example: merge with suppliers
        suppliers = self.fw.get_snapshot("suppliers")
        if suppliers is not None:
            df = df.merge(suppliers, left_on="supplierId", right_on="id", how="left")
        return df


class MyExporter(StandardExporter):
    """Define the export."""

    @property
    def snapshot_name(self) -> str:
        return "export_optiply_my_data"  # Snapshot file name

    @property
    def stream_name(self) -> str:
        return "MyData"  # Singer stream name

    @property
    def endpoint_path(self) -> str:
        return "/my-endpoint"  # Optiply API endpoint

    def is_enabled(self) -> bool:
        # Optional: check config flag
        return self.fw.config.export_my_data


# Add to registry
EXPORTER_REGISTRY = {
    "my_export": MyExporter,
}
```

### Available Hooks

| Method | When Called | Use For |
|--------|-------------|---------|
| `preprocess_raw(df)` | After exploding JSON | Initial transformations |
| `select_columns(df)` | After preprocess | Select & rename columns |
| `filter_records(df)` | After select | Filter rows (e.g., remove synced) |
| `enrich_data(df)` | After filter | Merge with other snapshots |
| `transform_records(df)` | After enrich | Complex transformations |
| `format_output(df)` | Final step | Target-specific formatting |

### Properties to Override

| Property | Required | Description |
|----------|----------|-------------|
| `snapshot_name` | Yes | Name of snapshot CSV (without .csv) |
| `stream_name` | Yes | Output stream name for singer |
| `endpoint_path` | Yes | Optiply API endpoint (e.g., `/products`) |
| `api_endpoint` | No | Full API URL (default: base_url + endpoint_path) |
| `attributes_column` | No | JSON column to explode (default: `attributes`) |

### Optional Methods to Override

| Method | Description |
|--------|-------------|
| `is_enabled()` | Return False to skip this export |
| `get_base_url()` | Custom URL for fetching records |
| `get_resend_url()` | Custom URL for resend by IDs |
| `_get_resend_ids()` | Get resend IDs from config |

---

## Complex Export (Advanced)

If your export needs custom API calls, nested data, or complex logic, create a standalone class in `exporters.py`:

```python
# In utils/exporters.py

class MyComplexExporter(BaseExporter):
    """For exports with custom logic."""

    def run(self) -> bool:
        # 1. Fetch data your way
        data = self.auth.get_data(f"{self.optiply_base_url}/my-endpoint")
        df = pd.DataFrame(data)

        # 2. Custom processing
        df = self._custom_processing(df)

        # 3. Output
        if not df.empty:
            gs.to_singer(df, "MyStream", self.OUTPUT_DIR)

        return True

    def _custom_processing(self, df):
        # Your custom logic
        return df
```

Then call it directly in the notebook:

```python
from utils.exporters import MyComplexExporter
exporter = MyComplexExporter(config, auth, SNAPSHOT_DIR, OUTPUT_DIR)
exporter.run()
```

---

## Configuration

Config flags are set in `ConfigManager` (see `utils/config.py`):

- `export_buy_orders` - Enable buy order export
- `export_stock` - Enable stock updates (Shopify/WooCommerce)
- `export_production_orders` - Enable production orders
- `export_stock_transfers` - Enable stock transfers
- Target-specific flags (e.g., `use_lot`, `map_batch`)

Flags can be overridden per-tenant in hotglue target config.

---

## Testing

Run in test mode:

```bash
IS_TEST=TRUE python -c "
from utils.config import ConfigManager
from utils.auth import OptiplyAuthenticator
from utils.framework import ExportFramework
from utils.exports import run_all_exporters

config = ConfigManager('snapshots', '.')
auth = OptiplyAuthenticator(config.api_creds, 'snapshots/tenant-config.json')
fw = ExportFramework(config, auth, 'snapshots', 'etl-output')

run_all_exporters(fw)
"
```

Output goes to `etl-output/` directory.

---

## File Structure

```
export/
├── etl.ipynb           # Main ETL notebook
├── README.md           # This file
├── requirements.txt    # Dependencies
├── snapshots/          # CSV snapshots
│   └── tenant-config.json
└── utils/
    ├── __init__.py
    ├── framework.py   # Core (don't touch)
    ├── exports.py     # Add exports here!
    ├── exporters.py   # Complex exports
    ├── config.py
    ├── auth.py
    └── tools.py
```
