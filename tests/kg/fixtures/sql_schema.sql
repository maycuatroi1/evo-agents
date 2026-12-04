-- The SQLite database of northwind, a fictional shop, for the sql connector (evo_agents.kg.connectors.sql) and its tests.
-- Two logical schemas share the one file, crm and billing, as the app labels of a Django project name its tables.
-- billing_invoice.customer_id is a declared foreign key; billing_payment.invoice_ref is one nobody declared, whose
-- values all lie among the sparse invoice ids; billing_payment.attempts is a decoy: small integers that lie among
-- the dense ids of billing_tax_rate as much shifted by one as not. Rows exist for the inference of join keys only.

CREATE TABLE crm_customer (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT
);

CREATE TABLE crm_contact (
    customer_id INTEGER NOT NULL REFERENCES crm_customer (id),
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (customer_id, kind)
);

CREATE TABLE billing_tax_rate (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    percent REAL NOT NULL
);

CREATE TABLE billing_invoice (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES crm_customer (id),
    tax_rate_id INTEGER REFERENCES billing_tax_rate,
    total_cents INTEGER NOT NULL,
    issued_on TEXT NOT NULL
);

CREATE TABLE billing_payment (
    id INTEGER PRIMARY KEY,
    invoice_ref INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    attempts INTEGER NOT NULL
);

CREATE VIEW billing_open_invoice AS
SELECT i.id, i.customer_id, i.total_cents - coalesce(sum(p.amount_cents), 0) AS due_cents
FROM billing_invoice AS i LEFT JOIN billing_payment AS p ON p.invoice_ref = i.id
GROUP BY i.id, i.customer_id, i.total_cents;

INSERT INTO crm_customer (id, email, name) VALUES
    (11, 'ada@lumenops.example', 'Ada'),
    (23, 'bo@lumenops.example', 'Bo'),
    (37, 'cy@lumenops.example', 'Cy'),
    (41, 'di@lumenops.example', 'Di');

INSERT INTO crm_contact (customer_id, kind, value) VALUES
    (11, 'phone', '+1 555 0101'),
    (23, 'phone', '+1 555 0102');

INSERT INTO billing_tax_rate (id, label, percent) VALUES (1, 'none', 0), (2, 'reduced', 5), (3, 'standard', 10), (4, 'luxury', 20);

INSERT INTO billing_invoice (id, customer_id, tax_rate_id, total_cents, issued_on) VALUES
    (1001, 11, 3, 12000, '2026-01-05'),
    (1013, 23, 3, 4500, '2026-01-09'),
    (1025, 11, 2, 980, '2026-02-01'),
    (1037, 37, 3, 25000, '2026-02-14'),
    (1049, 41, 1, 3300, '2026-03-02'),
    (1061, 23, 4, 72000, '2026-03-20'),
    (1073, 37, 3, 1500, '2026-04-11'),
    (1085, 41, 3, 8800, '2026-04-30');

INSERT INTO billing_payment (id, invoice_ref, amount_cents, attempts) VALUES
    (1, 1001, 12000, 1),
    (2, 1013, 2000, 2),
    (3, 1013, 2500, 1),
    (4, 1025, 980, 3),
    (5, 1037, 25000, 1),
    (6, 1049, 3300, 2),
    (7, 1061, 70000, 1),
    (8, 1073, 1500, 3),
    (9, 1085, 8800, 2);
