SELECT 'processed_orders' AS table_name, COUNT(*) AS row_count FROM processed_orders
UNION ALL
SELECT 'invalid_orders', COUNT(*) FROM invalid_orders
UNION ALL
SELECT 'invalid_products', COUNT(*) FROM invalid_products;

SELECT id, source_type, source_name, checksum_sha256
FROM etl_batches ORDER BY id;

SELECT COUNT(*) AS dangling_order_versions
FROM processed_orders AS p
LEFT JOIN product_versions AS v
  ON (p.product_version_id, p.product_id) = (v.version_id, v.product_id)
WHERE v.version_id IS NULL;

SELECT status, COUNT(*) AS number_of_order_items
FROM order_states GROUP BY status ORDER BY status;

SELECT
  (SELECT COUNT(*) FROM invalid_orders WHERE batch_id IS NULL) AS invalid_orders_without_batch,
  (SELECT COUNT(*) FROM invalid_products WHERE batch_id IS NULL) AS invalid_products_without_batch;

SELECT p.order_item_id, p.product_id, v.version_id, v.title, v.category,
       p.quantity, p.unit_price, p.revenue
FROM processed_orders AS p
JOIN product_versions AS v ON v.version_id = p.product_version_id
ORDER BY p.order_item_id LIMIT 20;

DO $$
BEGIN
    IF (SELECT COUNT(*) FROM etl_batches
        WHERE source_name IN ('legacy-migration://orders', 'legacy-migration://products')) <> 2 THEN
        RAISE EXCEPTION 'Expected 2 legacy migration batches';
    END IF;

    IF EXISTS (
        SELECT 1 FROM processed_orders AS p
        LEFT JOIN product_versions AS v
          ON p.product_version_id = v.version_id
         AND p.product_id = v.product_id
        WHERE v.version_id IS NULL
    ) THEN
        RAISE EXCEPTION 'At least one processed order has no matching product version';
    END IF;

    IF EXISTS (
        SELECT 1 FROM processed_orders AS p
        LEFT JOIN order_states AS st ON st.order_item_id = p.order_item_id
        WHERE st.order_item_id IS NULL OR st.status <> 'valid'
    ) THEN
        RAISE EXCEPTION 'At least one migrated processed order lacks valid order_state';
    END IF;

    IF EXISTS (SELECT 1 FROM invalid_orders WHERE batch_id IS NULL)
        OR EXISTS (SELECT 1 FROM invalid_products WHERE batch_id IS NULL) THEN
        RAISE EXCEPTION 'At least one invalid event has no migrated batch';
    END IF;
END;
$$;
