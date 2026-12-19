# Mini ETL Pipeline

A Python ETL pipeline for extracting, validating, transforming, and loading
e-commerce orders and product data into PostgreSQL.

**Status:** In development. The Extract, Transform, Load, orchestration,
and logging stages are implemented.

## Tech Stack

- Python
- Pandas
- Requests
- PostgreSQL
- Psycopg
- python-dotenv
- pytest
- Git and GitHub

## Data Sources

- **Orders:** CSV file with `order_item_id`, `order_id`, `product_id`,
  `quantity`, `unit_price`, and `date`.
- **Products:** REST API (DummyJSON) with product IDs, titles, and categories.

The pipeline uses the historical `unit_price` from orders rather than
the current product price from the API.

## Pipeline Architecture

```mermaid
flowchart TD
    CSV[Orders CSV] --> E[Extract]
    API[Products REST API] --> E
    E --> T[Transform]
    T --> L[Load]
    L --> DB[(PostgreSQL)]

    CLI[CLI and environment configuration] --> O[ETL Orchestrator]
    O --> E
    O --> T
    O --> L
    O --> LOG[Logging and execution statistics]
```

## Implemented Features

### Extract

- Read orders from a CSV file using Pandas.
- Fetch product data from a REST API using Requests.
- Retry requests on connection errors and timeouts.
- Calculate source checksums to detect data changes.
- Detect modifications to the CSV file during extraction.

### Transform

- Validate required IDs, quantities, and unit prices.
- Detect duplicate order-item IDs and product IDs.
- Convert numeric strings and flag invalid numeric values.
- Trim leading and trailing whitespace from valid product titles
  and categories.
- Join orders with product data and calculate
  `revenue = quantity * unit_price`.
- Detect orders without a matching valid product.
- Separate valid and invalid records while retaining validation
  error reasons.
- Preserve original values for records rejected during
  source-data validation.

The `transform_data(orders, products)` function returns three
Pandas DataFrames:

1. `processed_orders` — valid, enriched order items.
2. `invalid_orders` — invalid or unmatched order items with
   validation errors.
3. `invalid_products` — invalid products with validation errors.

### Load

- Load transformed data into PostgreSQL.
- Detect source changes using SHA-256 checksums.
- Skip database synchronization when both sources are unchanged.
- Synchronize orders using UPSERT operations.
- Maintain product history using Slowly Changing Dimension Type 2
  (SCD Type 2).
- Track order states and source processing batches.
- Store invalid records and validation errors for further analysis.
- Revalidate orders when the product catalog changes.
- Support complete and partial order snapshots.
- Protect existing data against unintended deletion caused by
  empty or unsafe snapshots.
- Execute database changes within a transaction.

### Orchestration

- Execute the complete ETL pipeline through `main.py`.
- Coordinate Extract, Transform, and Load through `run_etl()`.
- Configure execution through command-line arguments and
  environment variables.
- Handle execution failures and return appropriate process
  exit codes.
- Keep the ETL pipeline independent of the command-line interface.

### Logging and Execution Statistics

- Configurable logging levels.
- Console logging and optional file logging.
- Automatic creation of log directories.
- Append logs across multiple runs.
- Log the start and completion of each ETL stage.
- Report validation warnings and execution failures.
- Omit exception messages from formatted tracebacks to reduce
  the risk of exposing sensitive information.
- Generate a unique run ID for each ETL execution.
- Collect execution time for each stage and the complete pipeline.
- Report extracted, valid, and invalid record counts.
- Report source changes and order revalidation status.

## Database Structure

| Table | Purpose |
| --- | --- |
| `etl_batches` | Source processing batches and checksums |
| `product_versions` | Historical product versions |
| `processed_orders` | Valid and enriched order items |
| `order_states` | Current processing state of order items |
| `invalid_orders` | Rejected orders and validation errors |
| `invalid_products` | Rejected products and validation errors |

## Project Structure

```text
mini-etl-pipeline/
├── data/
│   └── orders.csv
├── sql/
│   ├── schema.sql
│   └── migrations/
├── tests/
├── .env.example
├── .gitignore
├── extract.py
├── transform.py
├── load.py
├── etl_pipeline.py
├── logging_config.py
├── main.py
├── requirements.txt
└── README.md
```

## Local Setup

Run the following commands from the project root.

### 1. Create a Virtual Environment

```bash
python -m venv .venv
```

Activate it on Windows (Command Prompt):

```bat
.venv\Scripts\activate.bat
```

Or on macOS/Linux:

```bash
source .venv/bin/activate
```

### 2. Install Dependencies

```bash
python -m pip install -r requirements.txt
```

### 3. Configure PostgreSQL

Install PostgreSQL and create the following databases:

- `mini_etl` — application database.
- `mini_etl_integration_test` — integration test database.

Initialize the application database by executing `sql/schema.sql`.

For example, using psql:

```bash
psql -U postgres -d mini_etl -f sql/schema.sql
```

The schema can also be initialized using pgAdmin.

### 4. Configure Environment Variables

Create a `.env` file based on `.env.example`.

On Windows (Command Prompt):

```bat
copy .env.example .env
```

On macOS/Linux:

```bash
cp .env.example .env
```

Update the database connection settings, including the PostgreSQL
password.

Do not commit the `.env` file to version control.

## Running the Pipeline

Run the ETL pipeline using the configured settings:

```bash
python main.py
```

Display available command-line arguments:

```bash
python main.py --help
```

Run the pipeline with custom data sources:

```bash
python main.py --orders-path data/orders.csv --api-url "https://dummyjson.com/products?limit=0"
```

Enable detailed logging and save logs to a file:

```bash
python main.py --log-level DEBUG --log-file logs/etl.log
```

Run the pipeline with a partial orders snapshot:

```bash
python main.py --no-snapshot-is-complete
```

## Configuration

Configuration values are resolved in the following order:

1. Command-line arguments.
2. Environment variables, including values loaded from `.env`.
3. Built-in defaults.

Existing environment variables take precedence over values
loaded from `.env`.

| CLI argument | Environment variable | Default |
| --- | --- | --- |
| `--orders-path` | `ORDERS_PATH` | `data/orders.csv` |
| `--api-url` | `API_URL` | `https://dummyjson.com/products?limit=0` |
| `--snapshot-is-complete` | `SNAPSHOT_IS_COMPLETE` | `true` |
| `--allow-empty-snapshot` | `ALLOW_EMPTY_SNAPSHOT` | `false` |
| `--allow-empty-catalog` | `ALLOW_EMPTY_CATALOG` | `false` |
| `--log-level` | `LOG_LEVEL` | `INFO` |
| `--log-file` | `LOG_FILE` | Not configured |

Boolean CLI arguments also support explicit negative forms:

- `--no-snapshot-is-complete`
- `--no-allow-empty-snapshot`
- `--no-allow-empty-catalog`

Supported Boolean environment values are:

- `true`, `1`, `yes`
- `false`, `0`, `no`

### Snapshot Safety

A complete orders snapshot represents the full current set
of orders. Missing order items may be removed from the database
when the applicable safety conditions are satisfied.

Use `--no-snapshot-is-complete` when processing a partial dataset
that does not contain all existing orders.

Empty snapshots and empty product catalogs are rejected by default
to protect existing data.

## Exit Codes

| Code | Description |
| --- | --- |
| `0` | Successful execution or help output |
| `1` | Runtime or initialization failure |
| `2` | Invalid command-line arguments or configuration |

## Execution Statistics

The `run_etl()` function returns execution statistics, including:

- Unique run ID.
- Extract, Transform, Load, and total execution time in seconds.
- Number of extracted order and product rows.
- Number of valid and invalid order and product rows.
- Whether the orders source has changed.
- Whether the product catalog has changed.
- Whether orders were revalidated during database synchronization.

Execution statistics are also written to the application logs
after a successful run.

## Testing

The project uses pytest for unit and integration testing.

The test suite covers:

- CSV and API extraction.
- Data validation and transformation.
- Source checksum calculation.
- Incremental database loading.
- Product version history.
- Transaction rollback.
- Snapshot safety.
- PostgreSQL integration.
- ETL orchestration.
- CLI configuration and exit codes.
- Logging and execution statistics.

Run the complete test suite:

```bash
python -m pytest -v
```

Run tests with compact output:

```bash
python -m pytest -q
```

PostgreSQL integration tests require a separate test database
configured through `TEST_DB_NAME`.

Do not use the application database as the integration test database.

**Current test suite:** 248 automated tests.

## Roadmap

- [x] Stage 1: Extract and Transform.
- [x] Stage 2: PostgreSQL and incremental data loading.
- [x] Stage 3: ETL orchestration, logging, and execution statistics.
- [ ] Stage 4: Docker and Docker Compose.
- [ ] Stage 5: Continuous integration with GitHub Actions.
- [ ] Stage 6: Basic Apache Airflow integration.
- [ ] Stage 7: Final refactoring and documentation.