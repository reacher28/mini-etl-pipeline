CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS etl_batches (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_type TEXT NOT NULL
        CHECK (source_type IN ('orders_csv', 'products_api')),
    source_name TEXT NOT NULL
        CHECK (BTRIM(source_name) <> ''),
    checksum_sha256 TEXT NOT NULL
        CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_etl_batches_latest
    ON etl_batches (source_type, source_name, id DESC);

CREATE TABLE IF NOT EXISTS product_versions (
    version_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id BIGINT NOT NULL CHECK (product_id > 0),
    title TEXT NOT NULL CHECK (BTRIM(title) <> ''),
    category TEXT NOT NULL CHECK (BTRIM(category) <> ''),
    observed_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    observed_to TIMESTAMPTZ,

    CONSTRAINT product_versions_valid_period
        CHECK (observed_to IS NULL OR observed_to > observed_from),
    CONSTRAINT product_versions_version_product_unique
        UNIQUE (version_id, product_id),
    CONSTRAINT product_versions_no_overlap
        EXCLUDE USING gist (
            product_id WITH =,
            tstzrange(observed_from, observed_to, '[)') WITH &&
        )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_product_versions_current
    ON product_versions (product_id)
    WHERE observed_to IS NULL;

CREATE TABLE IF NOT EXISTS processed_orders (
    order_item_id BIGINT PRIMARY KEY CHECK (order_item_id > 0),
    order_id BIGINT NOT NULL CHECK (order_id > 0),
    product_id BIGINT NOT NULL CHECK (product_id > 0),
    product_version_id BIGINT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
    date DATE NOT NULL,
    revenue NUMERIC(14, 2) NOT NULL
        CHECK (revenue >= 0 AND revenue = quantity * unit_price),

    CONSTRAINT processed_orders_product_version_fk
        FOREIGN KEY (product_version_id, product_id)
        REFERENCES product_versions (version_id, product_id)
);

CREATE INDEX IF NOT EXISTS idx_processed_orders_product_id
    ON processed_orders (product_id);

CREATE TABLE IF NOT EXISTS order_states (
    order_item_id BIGINT PRIMARY KEY CHECK (order_item_id > 0),
    last_batch_id BIGINT NOT NULL REFERENCES etl_batches (id),
    status TEXT NOT NULL CHECK (status IN ('valid', 'invalid')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS invalid_orders (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id BIGINT NOT NULL REFERENCES etl_batches (id),
    order_item_id BIGINT CHECK (order_item_id > 0),
    raw_data JSONB NOT NULL
        CHECK (jsonb_typeof(raw_data) = 'object'),
    validation_errors JSONB NOT NULL
        CHECK (
            CASE
                WHEN jsonb_typeof(validation_errors) = 'array'
                THEN jsonb_array_length(validation_errors) > 0
                ELSE FALSE
            END
        )
);

CREATE INDEX IF NOT EXISTS idx_invalid_orders_batch_id
    ON invalid_orders (batch_id);

CREATE INDEX IF NOT EXISTS idx_invalid_orders_order_item_id
    ON invalid_orders (order_item_id)
    WHERE order_item_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS invalid_products (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id BIGINT NOT NULL REFERENCES etl_batches (id),
    raw_data JSONB NOT NULL
        CHECK (jsonb_typeof(raw_data) = 'object'),
    validation_errors JSONB NOT NULL
        CHECK (
            CASE
                WHEN jsonb_typeof(validation_errors) = 'array'
                THEN jsonb_array_length(validation_errors) > 0
                ELSE FALSE
            END
        )
);

CREATE INDEX IF NOT EXISTS idx_invalid_products_batch_id
    ON invalid_products (batch_id);