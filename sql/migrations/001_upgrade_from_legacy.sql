BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '10s';

DO $$
BEGIN
    IF to_regclass('public.processed_orders') IS NULL
       OR to_regclass('public.invalid_orders') IS NULL
       OR to_regclass('public.invalid_products') IS NULL THEN
        RAISE EXCEPTION 'Missing legacy tables. This migration needs the OLD mini_etl schema';
    END IF;

    IF to_regclass('public.etl_batches') IS NOT NULL
       OR to_regclass('public.order_states') IS NOT NULL THEN
        RAISE EXCEPTION 'Database seems already migrated (etl_batches/order_states exists)';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'processed_orders'
          AND column_name = 'product_name'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'processed_orders'
          AND column_name = 'category'
    ) THEN
        RAISE EXCEPTION 'Expected legacy processed_orders.product_name and category columns';
    END IF;
END;
$$;

LOCK TABLE processed_orders, invalid_orders, invalid_products IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM processed_orders
        WHERE order_item_id <= 0 OR order_id <= 0 OR product_id <= 0
           OR BTRIM(product_name) = '' OR BTRIM(category) = ''
           OR revenue <> quantity * unit_price
    ) THEN
        RAISE EXCEPTION 'Legacy processed_orders has data incompatible with new constraints; correct it before migration';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            SELECT DISTINCT product_id, product_name, category
            FROM processed_orders
        ) AS descriptions
        GROUP BY product_id
        HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION 'Legacy orders contain multiple descriptions for one product_id; manual review required';
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE etl_batches (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_type TEXT NOT NULL
        CHECK (source_type IN ('orders_csv', 'products_api')),
    source_name TEXT NOT NULL CHECK (BTRIM(source_name) <> ''),
    checksum_sha256 TEXT NOT NULL
        CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_etl_batches_latest
    ON etl_batches (source_type, source_name, id DESC);

INSERT INTO etl_batches (source_type, source_name, checksum_sha256)
VALUES
    ('orders_csv', 'legacy-migration://orders', repeat('0', 64)),
    ('products_api', 'legacy-migration://products', repeat('f', 64));

CREATE TABLE IF NOT EXISTS product_versions (
    version_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id BIGINT NOT NULL CHECK (product_id > 0),
    title TEXT NOT NULL CHECK (BTRIM(title) <> ''),
    category TEXT NOT NULL CHECK (BTRIM(category) <> ''),
    observed_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    observed_to TIMESTAMPTZ
);

LOCK TABLE product_versions IN ACCESS EXCLUSIVE MODE;

INSERT INTO product_versions (product_id, title, category)
SELECT DISTINCT p.product_id, p.product_name, p.category
FROM processed_orders AS p
WHERE NOT EXISTS (
    SELECT 1 FROM product_versions AS v WHERE v.product_id = p.product_id
);

ALTER TABLE processed_orders
    ADD COLUMN product_version_id BIGINT;

UPDATE processed_orders AS p
SET product_version_id = (
    SELECT v.version_id
    FROM product_versions AS v
    WHERE v.product_id = p.product_id
      AND v.title = p.product_name
      AND v.category = p.category
    ORDER BY (v.observed_to IS NULL) DESC, v.observed_from DESC, v.version_id DESC
    LIMIT 1
);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM processed_orders WHERE product_version_id IS NULL
    ) THEN
        RAISE EXCEPTION 'Some legacy orders have no matching product version; nothing was committed';
    END IF;
END;
$$;

ALTER TABLE product_versions
    ADD CONSTRAINT product_versions_valid_period
        CHECK (observed_to IS NULL OR observed_to > observed_from),
    ADD CONSTRAINT product_versions_version_product_unique
        UNIQUE (version_id, product_id),
    ADD CONSTRAINT product_versions_no_overlap
        EXCLUDE USING gist (
            product_id WITH =,
            tstzrange(observed_from, observed_to, '[)') WITH &&
        );

CREATE UNIQUE INDEX IF NOT EXISTS idx_product_versions_current
    ON product_versions (product_id)
    WHERE observed_to IS NULL;

ALTER TABLE processed_orders
    ALTER COLUMN product_version_id SET NOT NULL,
    ADD CHECK (order_item_id > 0),
    ADD CHECK (order_id > 0),
    ADD CHECK (product_id > 0),
    ADD CHECK (revenue >= 0 AND revenue = quantity * unit_price),
    ADD CONSTRAINT processed_orders_product_version_fk
        FOREIGN KEY (product_version_id, product_id)
        REFERENCES product_versions (version_id, product_id);

CREATE INDEX idx_processed_orders_product_id
    ON processed_orders (product_id);

ALTER TABLE processed_orders
    DROP COLUMN product_name,
    DROP COLUMN category;

CREATE TABLE order_states (
    order_item_id BIGINT PRIMARY KEY CHECK (order_item_id > 0),
    last_batch_id BIGINT NOT NULL REFERENCES etl_batches (id),
    status TEXT NOT NULL CHECK (status IN ('valid', 'invalid')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE invalid_orders
    ADD COLUMN batch_id BIGINT,
    ADD COLUMN order_item_id BIGINT CHECK (order_item_id > 0);

ALTER TABLE invalid_products
    ADD COLUMN batch_id BIGINT;

UPDATE invalid_orders
SET batch_id = (
    SELECT id FROM etl_batches WHERE source_name = 'legacy-migration://orders'
);

UPDATE invalid_products
SET batch_id = (
    SELECT id FROM etl_batches WHERE source_name = 'legacy-migration://products'
);

WITH raw_ids AS (
    SELECT id, BTRIM(raw_data ->> 'order_item_id') AS raw_id
    FROM invalid_orders
), normalized AS (
    SELECT id, raw_id, LTRIM(LTRIM(raw_id, '+'), '0') AS digits
    FROM raw_ids
)
UPDATE invalid_orders AS io
SET order_item_id = CASE
    WHEN n.raw_id ~ '^\+?[0-9]+$'
         AND CHAR_LENGTH(n.digits) BETWEEN 1 AND 19
    THEN CASE
        WHEN n.digits::NUMERIC <= 9223372036854775807
        THEN n.digits::BIGINT
        ELSE NULL
    END
    ELSE NULL
END
FROM normalized AS n
WHERE io.id = n.id;

ALTER TABLE invalid_orders
    ALTER COLUMN batch_id SET NOT NULL,
    ADD CONSTRAINT invalid_orders_batch_id_fkey
        FOREIGN KEY (batch_id) REFERENCES etl_batches (id);

ALTER TABLE invalid_products
    ALTER COLUMN batch_id SET NOT NULL,
    ADD CONSTRAINT invalid_products_batch_id_fkey
        FOREIGN KEY (batch_id) REFERENCES etl_batches (id);

CREATE INDEX idx_invalid_orders_batch_id ON invalid_orders (batch_id);
CREATE INDEX idx_invalid_orders_order_item_id
    ON invalid_orders (order_item_id)
    WHERE order_item_id IS NOT NULL;
CREATE INDEX idx_invalid_products_batch_id ON invalid_products (batch_id);

INSERT INTO order_states (order_item_id, last_batch_id, status)
SELECT p.order_item_id, b.id, 'valid'
FROM processed_orders AS p
CROSS JOIN etl_batches AS b
WHERE b.source_name = 'legacy-migration://orders';

INSERT INTO order_states (order_item_id, last_batch_id, status)
SELECT DISTINCT io.order_item_id, b.id, 'invalid'
FROM invalid_orders AS io
CROSS JOIN etl_batches AS b
WHERE b.source_name = 'legacy-migration://orders'
  AND io.order_item_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM order_states AS st WHERE st.order_item_id = io.order_item_id
  );

COMMIT;
