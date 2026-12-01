CREATE TABLE IF NOT EXISTS batches (
  id VARCHAR(36) PRIMARY KEY, batch_name VARCHAR(100) NOT NULL,
  request_key VARCHAR(100) NOT NULL UNIQUE, payload_hash VARCHAR(64) NOT NULL,
  created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS order_lines (
  batch_id VARCHAR(36) NOT NULL, order_ref VARCHAR(64) NOT NULL,
  cents BIGINT NOT NULL CHECK(cents > 0), PRIMARY KEY(batch_id,order_ref),
  FOREIGN KEY(batch_id) REFERENCES batches(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS payment_lines (
  batch_id VARCHAR(36) NOT NULL, bank_ref VARCHAR(64) NOT NULL, order_ref VARCHAR(64) NOT NULL,
  cents BIGINT NOT NULL CHECK(cents > 0), PRIMARY KEY(batch_id,bank_ref),
  INDEX idx_payment_order(batch_id,order_ref), FOREIGN KEY(batch_id) REFERENCES batches(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS runs (
  id VARCHAR(36) PRIMARY KEY,batch_id VARCHAR(36) NOT NULL UNIQUE,stage VARCHAR(20) NOT NULL,
  failures INT NOT NULL DEFAULT 0,created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  INDEX idx_run_queue(stage,created_at),FOREIGN KEY(batch_id) REFERENCES batches(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS entries (
  batch_id VARCHAR(36) NOT NULL, order_ref VARCHAR(64) NOT NULL, expected BIGINT NOT NULL, received BIGINT NOT NULL,
  receipts INT NOT NULL, kind VARCHAR(32) NOT NULL, PRIMARY KEY(batch_id,order_ref), FOREIGN KEY(batch_id) REFERENCES batches(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS issues (
  id VARCHAR(36) PRIMARY KEY,batch_id VARCHAR(36) NOT NULL,order_ref VARCHAR(64) NOT NULL,
  decision VARCHAR(12) NOT NULL DEFAULT 'OPEN',note VARCHAR(500),decided_at TIMESTAMP(6) NULL,
  UNIQUE KEY uq_issue(batch_id,order_ref), FOREIGN KEY(batch_id,order_ref) REFERENCES entries(batch_id,order_ref)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS audit (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,batch_id VARCHAR(36) NOT NULL,tool VARCHAR(40) NOT NULL,detail VARCHAR(640) NOT NULL,
  at_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),INDEX idx_audit_batch(batch_id,id),FOREIGN KEY(batch_id) REFERENCES batches(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS issue_reviewers (
  issue_id VARCHAR(36) PRIMARY KEY,
  identity_mode VARCHAR(12) NOT NULL,
  reviewer_name VARCHAR(80) NOT NULL,
  FOREIGN KEY(issue_id) REFERENCES issues(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS settlement_scopes (
  merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL, PRIMARY KEY(merchant,channel)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS batch_context (
  batch_id VARCHAR(36) PRIMARY KEY, merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL, business_day DATE NOT NULL,
  FOREIGN KEY(batch_id) REFERENCES batches(id),
  FOREIGN KEY(merchant,channel) REFERENCES settlement_scopes(merchant,channel),
  INDEX idx_context_scope(merchant,channel,business_day)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS cross_day_links (
  id VARCHAR(36) PRIMARY KEY, order_issue_id VARCHAR(36) NOT NULL UNIQUE, payment_issue_id VARCHAR(36) NOT NULL UNIQUE,
  merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL, order_ref VARCHAR(64) NOT NULL, bank_ref VARCHAR(64) NOT NULL,
  reviewer VARCHAR(80) NOT NULL, note VARCHAR(500) NOT NULL, confirmed_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  UNIQUE(merchant,channel,order_ref), UNIQUE(merchant,channel,bank_ref),
  FOREIGN KEY(order_issue_id) REFERENCES issues(id), FOREIGN KEY(payment_issue_id) REFERENCES issues(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS investigations (
  issue_id VARCHAR(36) PRIMARY KEY, assignee VARCHAR(80) NOT NULL,
  claimed_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  evidence_ref VARCHAR(96), close_note VARCHAR(500), closed_at TIMESTAMP(6) NULL,
  FOREIGN KEY(issue_id) REFERENCES issues(id),
  CHECK ((closed_at IS NULL AND evidence_ref IS NULL AND close_note IS NULL) OR
         (closed_at IS NOT NULL AND evidence_ref IS NOT NULL AND close_note IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS channel_statements (
  id VARCHAR(36) PRIMARY KEY, merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL,
  statement_ref VARCHAR(64) NOT NULL, batch_id VARCHAR(36) NOT NULL, bank_batch_id VARCHAR(36) NOT NULL,
  bank_ref VARCHAR(64) NOT NULL, UNIQUE(merchant,channel,statement_ref),
  FOREIGN KEY(batch_id) REFERENCES batch_context(batch_id), FOREIGN KEY(bank_batch_id) REFERENCES batch_context(batch_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_statement_lines (
  statement_id VARCHAR(36) NOT NULL, order_ref VARCHAR(64) NOT NULL, gross_cents BIGINT NOT NULL,
  fee_cents BIGINT NOT NULL, fee_ref VARCHAR(64), PRIMARY KEY(statement_id,order_ref),
  CHECK(gross_cents > 0 AND fee_cents >= 0 AND fee_cents <= gross_cents),
  FOREIGN KEY(statement_id) REFERENCES channel_statements(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_confirmations (
  statement_id VARCHAR(36) PRIMARY KEY, merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL,
  bank_ref VARCHAR(64) NOT NULL, reviewer VARCHAR(80) NOT NULL, note VARCHAR(500) NOT NULL,
  confirmed_at TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) NOT NULL,
  UNIQUE(merchant,channel,bank_ref), FOREIGN KEY(statement_id) REFERENCES channel_statements(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_order_uses (
  merchant VARCHAR(40) NOT NULL, channel VARCHAR(40) NOT NULL, order_ref VARCHAR(64) NOT NULL,
  statement_id VARCHAR(36) NOT NULL, PRIMARY KEY(merchant,channel,order_ref),
  FOREIGN KEY(statement_id,order_ref) REFERENCES channel_statement_lines(statement_id,order_ref),
  FOREIGN KEY(statement_id) REFERENCES channel_confirmations(statement_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_receipt_watches (
  statement_id VARCHAR(36) PRIMARY KEY, owner_name VARCHAR(80) NOT NULL, due_day DATE NOT NULL,
  reason VARCHAR(500) NOT NULL, opened_at TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) NOT NULL,
  FOREIGN KEY(statement_id) REFERENCES channel_statements(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_receipt_links (
  statement_id VARCHAR(36) PRIMARY KEY, bank_batch_id VARCHAR(36) NOT NULL,
  reviewer VARCHAR(80) NOT NULL, note VARCHAR(500) NOT NULL,
  linked_at TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) NOT NULL,
  FOREIGN KEY(statement_id) REFERENCES channel_receipt_watches(statement_id),
  FOREIGN KEY(bank_batch_id) REFERENCES batch_context(batch_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;
CREATE TABLE IF NOT EXISTS channel_watch_handoffs (
  statement_id VARCHAR(36) NOT NULL, revision INTEGER NOT NULL,
  from_owner VARCHAR(80) NOT NULL, to_owner VARCHAR(80) NOT NULL, reason VARCHAR(500) NOT NULL,
  transferred_at TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) NOT NULL,
  PRIMARY KEY(statement_id,revision), FOREIGN KEY(statement_id) REFERENCES channel_receipt_watches(statement_id),
  CHECK(revision > 0 AND from_owner <> to_owner)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_0900_bin;

