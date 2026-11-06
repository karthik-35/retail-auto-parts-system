-- Synthetic data for a NEW EMPTY schema only. All passwords are disabled.
-- Enable an account through the local set-password CLI command.
INSERT INTO stores (store_id, store_name, street_address, city, state_code) VALUES
(1, 'Main Parts Store', '100 Example Avenue', 'Chicago', 'IL'),
(2, 'Second Parts Store', '200 Example Avenue', 'Dallas', 'TX');
INSERT INTO customers (customer_id, full_name, email, username, password_hash) VALUES
(1, 'Demo Customer', 'demo@example.invalid', 'demo', '!disabled!');
INSERT INTO employees (store_id, full_name, email, username, password_hash, employee_role) VALUES
(1, 'Demo Manager', 'manager@example.invalid', 'manager', '!disabled!', 'Manager');
INSERT INTO suppliers (supplier_id, supplier_name, contact_email) VALUES
(1, 'Example Parts Supply', 'supply@example.invalid');
INSERT INTO parts (supplier_id, part_number, part_name, description, part_condition, price) VALUES
(1, 'BRK-001', 'Front Brake Pads', 'Replacement front brake pad set. Verify fitment before purchase.', 'NEW', 49.95),
(1, 'FLT-002', 'Engine Oil Filter', 'Replacement oil filter. Verify fitment before purchase.', 'NEW', 12.50),
(1, 'ALT-003', 'Rebuilt Alternator', 'Rebuilt alternator. Verify fitment before purchase.', 'REBUILT', 129.00);
INSERT INTO inventory (store_id, part_id, quantity_on_hand, reorder_level) VALUES
(1, 1, 20, 5), (1, 2, 40, 10), (1, 3, 6, 2),
(2, 1, 12, 5), (2, 2, 15, 5), (2, 3, 3, 2);
