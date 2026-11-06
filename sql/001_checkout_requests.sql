-- Additive migration. Preserves all existing tables and records.
-- A unique token serializes duplicate checkout POSTs across processes.
CREATE TABLE IF NOT EXISTS checkout_requests (
    token CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    customer_id INT NOT NULL,
    order_id INT DEFAULT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (token),
    UNIQUE KEY checkout_order (order_id),
    CONSTRAINT checkout_customer_fk FOREIGN KEY (customer_id) REFERENCES customers (customer_id),
    CONSTRAINT checkout_order_fk FOREIGN KEY (order_id) REFERENCES customer_orders (order_id)
) ENGINE=InnoDB;
